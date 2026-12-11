"""
Business logic for: enquiry -> artist, reservation, "sold" report, buyer confirmation, commission.

Payment model ("Option A"): the buyer pays the artist directly. The site only records the sale and the
commission the artist then owes. Views stay thin; everything that changes data lives here so it can be tested.
"""
import logging
import secrets
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import Artproducts, Enquiry, EnquiryMessage, Sale, SaleLog
from .services import notify, notify_team

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------
# settings (all optional - these defaults apply if you never add them)
# --------------------------------------------------------------------------
def site_url():
    return getattr(settings, 'SITE_URL', 'http://127.0.0.1:8000').rstrip('/')


def reserve_hours():
    return int(getattr(settings, 'RESERVE_HOURS', 72))


def commission_due_days():
    return int(getattr(settings, 'COMMISSION_DUE_DAYS', 7))


def link(url_name, token):
    return f'{site_url()}{reverse(url_name, args=[token])}'


def commission_percent_for(art):
    """Rate that applies to this artwork: the one frozen into its slot, else the site default."""
    if art.slot_id:
        return Decimal(art.slot.commission_percent)
    return Decimal(str(getattr(settings, 'DEFAULT_COMMISSION_PERCENT', '15')))


def _log(sale, text):
    SaleLog.objects.create(sale=sale, text=text[:250])


# --------------------------------------------------------------------------
# routing a new enquiry
# --------------------------------------------------------------------------
def artist_for(enquiry):
    """The artist who should receive this enquiry, or None (house art / art without an artist e-mail)."""
    art = enquiry.prod_id
    if art and art.source == Artproducts.SOURCE_ARTIST and art.artist_id and art.artist.email:
        return art.artist
    return None


def route_enquiry(enquiry):
    """Send a fresh enquiry to the artist. House listings are left with the admin exactly as before."""
    artist = artist_for(enquiry)
    if artist is None:
        return False
    enquiry.artist_status = Enquiry.ARTIST_NEW
    enquiry.access_token = secrets.token_urlsafe(32)
    enquiry.buyer_token = secrets.token_urlsafe(32)
    enquiry.save(update_fields=['artist_status', 'access_token', 'buyer_token'])
    EnquiryMessage.objects.create(
        enquiry=enquiry, sender=EnquiryMessage.BUYER,
        body=(enquiry.message or '').strip() or 'Hello, I am interested in this artwork.',
    )
    art = enquiry.prod_id
    notify(
        f'New enquiry for "{art.title}" - AEMS',
        f'Hi {artist.name},\n\n{enquiry.fullname or "A visitor"} is interested in your artwork "{art.title}".\n\n'
        f'Open the enquiry, read the message and accept or decline it here:\n'
        f'{link("artist_thread", enquiry.access_token)}\n\n'
        f'Keep this link private - it is your login for this enquiry.\n\n- AEMS team',
        artist.email,
    )
    notify(
        'We passed your enquiry to the artist - AEMS',
        f'Hi {enquiry.fullname or "there"},\n\nYour enquiry {enquiry.enquirynumber} for "{art.title}" has been sent '
        f'to the artist. You can follow the conversation and reply here:\n'
        f'{link("buyer_thread", enquiry.buyer_token)}\n\n- AEMS team',
        enquiry.email,
    )
    notify_team(
        f'Enquiry {enquiry.enquirynumber} routed to {artist.name}',
        f'"{art.title}" - from {enquiry.fullname} ({enquiry.email}). The artist was asked to respond.',
    )
    return True


# --------------------------------------------------------------------------
# the conversation
# --------------------------------------------------------------------------
def post_message(enquiry, sender, body):
    body = (body or '').strip()
    if not body:
        raise ValidationError('Write a message first.')
    if len(body) > 2000:
        raise ValidationError('Messages can be at most 2000 characters.')
    if not enquiry.thread_open:
        raise ValidationError('This conversation is closed.')
    message = EnquiryMessage.objects.create(enquiry=enquiry, sender=sender, body=body)
    art = enquiry.prod_id
    title = art.title if art else 'the artwork'
    if sender == EnquiryMessage.ARTIST:
        notify(
            f'New reply about "{title}" - AEMS',
            f'The artist replied:\n\n{body}\n\nReply here: {link("buyer_thread", enquiry.buyer_token)}\n\n- AEMS team',
            enquiry.email,
        )
    elif art and art.artist_id:
        notify(
            f'New message about "{title}" - AEMS',
            f'{enquiry.fullname or "The visitor"} wrote:\n\n{body}\n\n'
            f'Reply here: {link("artist_thread", enquiry.access_token)}\n\n- AEMS team',
            art.artist.email,
        )
    return message


# --------------------------------------------------------------------------
# accept / decline / reservation
# --------------------------------------------------------------------------
def _locked(enquiry):
    enquiry = Enquiry.objects.select_for_update().get(pk=enquiry.pk)
    if not enquiry.prod_id_id:
        raise ValidationError('This artwork no longer exists.')
    art = Artproducts.objects.select_for_update().get(pk=enquiry.prod_id_id)   # no select_related: nullable joins and row locks do not mix on every database
    return enquiry, art


@transaction.atomic
def accept_enquiry(enquiry):
    """Artist accepts: the art is held for a few days and every other open enquiry for it is closed."""
    enquiry, art = _locked(enquiry)
    if enquiry.artist_status != Enquiry.ARTIST_NEW:
        raise ValidationError('This enquiry has already been handled.')
    if not art.can_enquire:
        raise ValidationError('This artwork is already reserved or sold.')

    now = timezone.now()
    art.sale_status = Artproducts.SALE_RESERVED
    art.reserved_until = now + timedelta(hours=reserve_hours())
    art.save(update_fields=['sale_status', 'reserved_until', 'updated_at'])
    enquiry.artist_status = Enquiry.ARTIST_ACCEPTED
    enquiry.accepted_at = now
    enquiry.save(update_fields=['artist_status', 'accepted_at'])

    others = Enquiry.objects.filter(
        prod_id=art, artist_status__in=[Enquiry.ARTIST_NEW, Enquiry.ARTIST_ACCEPTED]
    ).exclude(pk=enquiry.pk)
    for other in others:
        other.artist_status = Enquiry.ARTIST_CLOSED
        other.save(update_fields=['artist_status'])
        notify(
            f'"{art.title}" has been reserved - AEMS',
            f'Hi {other.fullname or "there"},\n\nThe artwork you asked about is now reserved for another buyer. '
            f'If it becomes available again we will list it on the site.\n\n- AEMS team',
            other.email,
        )
    notify(
        f'The artist accepted your enquiry - "{art.title}"',
        f'Hi {enquiry.fullname or "there"},\n\nGood news - the artist accepted your enquiry and is holding the '
        f'artwork for you for {reserve_hours()} hours. Continue the conversation here:\n'
        f'{link("buyer_thread", enquiry.buyer_token)}\n\n- AEMS team',
        enquiry.email,
    )
    return enquiry


@transaction.atomic
def decline_enquiry(enquiry):
    enquiry, art = _locked(enquiry)
    if enquiry.artist_status not in (Enquiry.ARTIST_NEW, Enquiry.ARTIST_ACCEPTED):
        raise ValidationError('This enquiry is already closed.')
    was_accepted = enquiry.artist_status == Enquiry.ARTIST_ACCEPTED
    enquiry.artist_status = Enquiry.ARTIST_DECLINED
    enquiry.save(update_fields=['artist_status'])
    if was_accepted and art.sale_status == Artproducts.SALE_RESERVED:
        art.sale_status = Artproducts.SALE_AVAILABLE
        art.reserved_until = None
        art.save(update_fields=['sale_status', 'reserved_until', 'updated_at'])
    notify(
        f'Update on your enquiry for "{art.title}"',
        f'Hi {enquiry.fullname or "there"},\n\nThe artist is not able to take this enquiry forward. '
        f'Please have a look at the other artworks on AEMS.\n\n- AEMS team',
        enquiry.email,
    )
    return enquiry


# --------------------------------------------------------------------------
# reporting and confirming a sale
# --------------------------------------------------------------------------
@transaction.atomic
def report_sale(enquiry, price):
    """Artist says "sold". The art goes into 'pending' until the buyer confirms."""
    enquiry, art = _locked(enquiry)
    if enquiry.artist_status != Enquiry.ARTIST_ACCEPTED:
        raise ValidationError('Accept the enquiry before reporting a sale.')
    if art.sale_status in (Artproducts.SALE_PENDING, Artproducts.SALE_SOLD) \
            or Sale.objects.filter(art=art).exclude(status=Sale.CANCELLED).exists():
        raise ValidationError('A sale is already recorded for this artwork.')
    try:
        price = Decimal(price)
    except Exception:  # noqa: BLE001
        raise ValidationError('Enter the price as a number.')
    if price <= 0:
        raise ValidationError('The price must be more than zero.')

    sale = Sale(
        art=art, enquiry=enquiry, artist=art.artist,
        buyer_name=enquiry.fullname, buyer_email=enquiry.email, buyer_mobnum=enquiry.mobnum,
        agreed_price=price, commission_percent=commission_percent_for(art),
    )
    sale.recalculate()
    sale.save()
    art.sale_status = Artproducts.SALE_PENDING
    art.reserved_until = None
    art.save(update_fields=['sale_status', 'reserved_until', 'updated_at'])
    _log(sale, f'Artist reported the sale at Rs. {price}.')

    notify(
        f'Please confirm your purchase - "{art.title}"',
        f'Hi {sale.buyer_name or "there"},\n\nThe artist says you bought "{art.title}" for Rs. {price}. '
        f'Please confirm (or tell us if something is wrong) here:\n{link("sale_confirm", sale.buyer_token)}\n\n'
        f'- AEMS team',
        sale.buyer_email,
    )
    notify_team(
        f'Sale reported: {sale.reference}',
        f'{art.artist.name} reported "{art.title}" sold for Rs. {price}. Waiting for the buyer to confirm.',
    )
    return sale


def _finalise(sale, by):
    """Shared by buyer confirmation and admin confirmation."""
    now = timezone.now()
    sale.status = Sale.CONFIRMED
    sale.confirmed_at = now
    sale.confirmed_by = by
    sale.commission_due_on = timezone.localdate() + timedelta(days=commission_due_days())
    sale.save()

    art = sale.art
    art.sale_status = Artproducts.SALE_SOLD
    art.reserved_until = None
    art.sold_at = now
    art.save(update_fields=['sale_status', 'reserved_until', 'sold_at', 'updated_at'])
    Enquiry.objects.filter(
        prod_id=art, artist_status__in=[Enquiry.ARTIST_NEW, Enquiry.ARTIST_ACCEPTED]
    ).update(artist_status=Enquiry.ARTIST_CLOSED)
    _log(sale, f'Sale confirmed by {by}. Commission Rs. {sale.commission_amount} due by {sale.commission_due_on}.')

    notify(
        f'Sale confirmed - commission due ({sale.reference})',
        f'Hi {sale.artist.name},\n\nThe sale of "{art.title}" for Rs. {sale.agreed_price} is confirmed.\n'
        f'AEMS commission ({sale.commission_percent}%): Rs. {sale.commission_amount}, '
        f'due by {sale.commission_due_on:%d %b %Y}.\nYou keep: Rs. {sale.artist_amount}.\n\n- AEMS team',
        sale.artist.email,
    )
    notify(
        f'Your purchase receipt - {sale.reference}',
        f'Hi {sale.buyer_name or "there"},\n\nThank you. Receipt {sale.reference}:\n'
        f'Artwork: {art.title}\nArtist: {sale.artist.name}\nPrice: Rs. {sale.agreed_price}\n'
        f'Date: {now:%d %b %Y}\n\n- AEMS team',
        sale.buyer_email,
    )
    notify_team(
        f'Sale confirmed: {sale.reference}',
        f'"{art.title}" sold for Rs. {sale.agreed_price}. Commission Rs. {sale.commission_amount} '
        f'due from {sale.artist.name} by {sale.commission_due_on}.',
    )


@transaction.atomic
def buyer_respond(sale, confirm, note=''):
    sale = Sale.objects.select_for_update().select_related('art', 'artist').get(pk=sale.pk)
    if sale.status != Sale.REPORTED:
        raise ValidationError('This sale has already been handled.')
    if confirm:
        _finalise(sale, 'buyer')
    else:
        sale.status = Sale.DISPUTED
        sale.buyer_note = (note or '').strip()[:1000]
        sale.save()
        _log(sale, f'Buyer disputed the sale. Note: {sale.buyer_note or "-"}')
        notify_team(
            f'Sale disputed: {sale.reference}',
            f'The buyer says something is wrong with "{sale.art.title}" (reported Rs. {sale.agreed_price}).\n'
            f'Note: {sale.buyer_note or "-"}\nPlease review it in the admin panel.',
        )
    return sale


@transaction.atomic
def admin_confirm_sale(sale, user, final_price=None):
    sale = Sale.objects.select_for_update().select_related('art', 'artist').get(pk=sale.pk)
    if sale.status not in (Sale.REPORTED, Sale.DISPUTED):
        raise ValidationError('Only a waiting or disputed sale can be confirmed.')
    if final_price is not None:
        final_price = Decimal(final_price)
        if final_price <= 0:
            raise ValidationError('The price must be more than zero.')
        if final_price != sale.agreed_price:
            _log(sale, f'Price changed by {user} from Rs. {sale.agreed_price} to Rs. {final_price}.')
            sale.agreed_price = final_price
            sale.recalculate()
    _log(sale, f'Admin {user} confirmed the sale.')
    _finalise(sale, 'admin')
    return sale


@transaction.atomic
def admin_cancel_sale(sale, user):
    sale = Sale.objects.select_for_update().select_related('art', 'artist').get(pk=sale.pk)
    if sale.status not in (Sale.REPORTED, Sale.DISPUTED):
        raise ValidationError('Only a waiting or disputed sale can be cancelled.')
    sale.status = Sale.CANCELLED
    sale.save()
    art = sale.art
    art.sale_status = Artproducts.SALE_AVAILABLE
    art.reserved_until = None
    art.save(update_fields=['sale_status', 'reserved_until', 'updated_at'])
    _log(sale, f'Admin {user} cancelled the sale. The artwork is available again.')
    notify(
        f'Sale cancelled - "{art.title}"',
        f'Hi {sale.artist.name},\n\nSale {sale.reference} was cancelled by our team and the artwork is '
        f'available again.\n\n- AEMS team',
        sale.artist.email,
    )
    return sale


# --------------------------------------------------------------------------
# commission
# --------------------------------------------------------------------------
@transaction.atomic
def mark_commission_paid(sale, user, reference='', note=''):
    sale = Sale.objects.select_for_update().select_related('art', 'artist').get(pk=sale.pk)
    if sale.status != Sale.CONFIRMED:
        raise ValidationError('Only a confirmed sale can have its commission recorded.')
    sale.status = Sale.COMMISSION_PAID
    sale.commission_paid_at = timezone.now()
    sale.commission_reference = (reference or '').strip()[:120]
    sale.commission_note = (note or '').strip()[:250]
    sale.save()
    _log(sale, f'Commission Rs. {sale.commission_amount} recorded as received by {user}.')
    notify(
        f'Commission received - {sale.reference}',
        f'Hi {sale.artist.name},\n\nWe received the commission of Rs. {sale.commission_amount} for '
        f'"{sale.art.title}". Thank you!\n\n- AEMS team',
        sale.artist.email,
    )
    return sale


def artist_has_overdue_commission(artist):
    return Sale.objects.filter(
        artist=artist, status=Sale.CONFIRMED, commission_due_on__lt=timezone.localdate()
    ).exists()


# --------------------------------------------------------------------------
# housekeeping (run from the management command; safe to run repeatedly)
# --------------------------------------------------------------------------
def release_expired_reservations(now=None):
    now = now or timezone.now()
    ids = list(Artproducts.objects.filter(
        sale_status=Artproducts.SALE_RESERVED, reserved_until__lt=now
    ).values_list('id', flat=True))
    if not ids:
        return 0
    Enquiry.objects.filter(prod_id_id__in=ids, artist_status=Enquiry.ARTIST_ACCEPTED).update(
        artist_status=Enquiry.ARTIST_CLOSED)
    Artproducts.objects.filter(id__in=ids).update(sale_status=Artproducts.SALE_AVAILABLE, reserved_until=None)
    return len(ids)


def remind_pending_buyers(now=None, after_days=3):
    now = now or timezone.now()
    pending = Sale.objects.filter(
        status=Sale.REPORTED, buyer_reminded=False, reported_at__lte=now - timedelta(days=after_days)
    ).select_related('art', 'artist')
    count = 0
    for sale in pending:
        notify(
            f'Reminder: please confirm your purchase - "{sale.art.title}"',
            f'Hi {sale.buyer_name or "there"},\n\nPlease confirm your purchase here:\n'
            f'{link("sale_confirm", sale.buyer_token)}\n\n- AEMS team',
            sale.buyer_email,
        )
        notify_team(f'Buyer has not confirmed {sale.reference}',
                    f'No reply for {after_days} days. You can confirm it yourself in the admin panel.')
        sale.buyer_reminded = True
        sale.save(update_fields=['buyer_reminded'])
        count += 1
    return count


def notify_overdue_commissions(today=None):
    today = today or timezone.localdate()
    overdue = Sale.objects.filter(
        status=Sale.CONFIRMED, overdue_notified=False, commission_due_on__lt=today
    ).select_related('art', 'artist')
    count = 0
    for sale in overdue:
        notify(
            f'Commission overdue - {sale.reference}',
            f'Hi {sale.artist.name},\n\nThe commission of Rs. {sale.commission_amount} for "{sale.art.title}" '
            f'was due on {sale.commission_due_on:%d %b %Y}. Please pay it so we can offer you new slots.\n\n'
            f'- AEMS team',
            sale.artist.email,
        )
        notify_team(f'Commission overdue: {sale.reference}',
                    f'{sale.artist.name} owes Rs. {sale.commission_amount} (due {sale.commission_due_on}).')
        sale.overdue_notified = True
        sale.save(update_fields=['overdue_notified'])
        count += 1
    return count


def housekeeping():
    return {
        'released': release_expired_reservations(),
        'buyer_reminders': remind_pending_buyers(),
        'overdue_notices': notify_overdue_commissions(),
    }
