"""
Online payment for the artist's display-slot fee, via Razorpay (test mode by default).

The buyer-side rule stays unchanged: a buyer never pays the site (see artapp/sales.py). This module is
only for the slot fee the *artist* owes the site to put their art online - a normal "pay us" transaction.

Flow
----
1. offer_slot() (services.py) sends the artist a link: /pay/<slot.payment_token>/
2. That page shows the amount due and a "Pay" button (Razorpay Checkout, test mode).
3. The browser calls create_order -> we open a Razorpay order for the amount and return its id.
4. Razorpay Checkout collects card/UPI details and calls our page back with a signature.
5. verify_order checks that signature (so the amount cannot be tampered with from the browser),
   then calls services.record_payment - the same function the admin's manual "Record payment" uses,
   so a slot goes ACTIVE exactly the same way whether it was paid online or recorded by hand.
6. The optional webhook does the same verify+record if the browser tab is closed before step 5 runs,
   so a real payment is never lost. Safe to leave unconfigured for a demo.
"""
import hashlib
import hmac
import json
import logging
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction

from .models import ArtistSlot, SlotPaymentOrder

logger = logging.getLogger(__name__)


class PaymentConfigError(Exception):
    """Razorpay keys are missing from settings - a setup problem, not a user error."""


def _keys():
    key_id = getattr(settings, 'RAZORPAY_KEY_ID', '')
    key_secret = getattr(settings, 'RAZORPAY_KEY_SECRET', '')
    if not key_id or not key_secret:
        raise PaymentConfigError(
            'RAZORPAY_KEY_ID / RAZORPAY_KEY_SECRET are not set in settings.py. '
            'Get free test keys from the Razorpay dashboard (Test Mode) and add them there.'
        )
    return key_id, key_secret


def _client():
    key_id = getattr(settings, "RAZORPAY_KEY_ID", "")
    key_secret = getattr(settings, "RAZORPAY_KEY_SECRET", "")
    if not key_id or not key_secret:
        raise PaymentConfigError("not configured")

    import razorpay  # imported lazily so the whole project does not need the package to run tests unrelated to this
    return razorpay.Client(auth=(key_id, key_secret))


def site_url():
    return getattr(settings, 'SITE_URL', 'http://127.0.0.1:8000').rstrip('/')


def slot_by_token(token):
    if not token or len(token) < 20:
        return None
    return ArtistSlot.objects.select_related('artist', 'plan').filter(payment_token=token).first()


def payment_link(slot):
    from django.urls import reverse
    return f'{site_url()}{reverse("slot_pay_page", args=[slot.payment_token])}'


# --------------------------------------------------------------------------
# creating an order (called when the artist clicks "Pay")
# --------------------------------------------------------------------------
@transaction.atomic

@transaction.atomic
def create_order(slot):
    slot = ArtistSlot.objects.select_for_update().get(pk=slot.pk)

    if slot.status != ArtistSlot.OFFERED:
        raise ValidationError('This slot is not waiting for payment.')

    balance = slot.balance
    if balance <= 0:
        raise ValidationError('Nothing is due on this slot.')

    # Read credentials once and use the same key for the entire operation.
    key_id, key_secret = _keys()

    client = _client()

    paise = int(
        (balance * 100).quantize(
            Decimal('1'),
            rounding=ROUND_HALF_UP
        )
    )

    try:
        razorpay_order = client.order.create({
            'amount': paise,
            'currency': 'INR',
            'receipt': f'slot-{slot.pk}',
            'notes': {
                'slot_id': str(slot.pk),
                'artist': slot.artist.name,
                'plan': slot.plan.name,
            },
        })
    except Exception:
        logger.exception(
            'Razorpay order.create failed for slot %s',
            slot.pk
        )
        raise ValidationError(
            'Could not start the payment. Please try again in a moment.'
        )

    order = SlotPaymentOrder.objects.create(
        slot=slot,
        amount=balance,
        order_id=razorpay_order['id']
    )

    return {
        'key_id': key_id,
        'order_id': order.order_id,
        'amount_paise': paise,
        'amount': str(balance),
        'currency': 'INR',
        'name': 'AEMS',
        'description': f'{slot.plan.name} - display slot for {slot.artist.name}',
        'prefill_name': slot.artist.name,
        'prefill_email': slot.artist.email,
        'prefill_contact': slot.artist.mobnum,
    }


# --------------------------------------------------------------------------
# verifying a payment (called from the Checkout success handler, and from the webhook)
# --------------------------------------------------------------------------
def _verify_signature(order_id, payment_id, signature):
    client = _client()
    try:
        client.utility.verify_payment_signature({
            'razorpay_order_id': order_id,
            'razorpay_payment_id': payment_id,
            'razorpay_signature': signature,
        })
        return True
    except Exception:  # noqa: BLE001 - razorpay.errors.SignatureVerificationError, or a malformed call
        return False


def verify_order(order_id, payment_id, signature):
    """Checkout callback path. Returns the Payment record on success.

    Deliberately NOT wrapped in one outer @transaction.atomic: when the signature is bad we need the
    FAILED status to survive even though we then raise ValidationError - and raising inside an atomic
    block rolls back everything written in it, including that save. So the failure path writes with a
    plain .update() (which commits immediately), and only the success path uses its own atomic block.
    """
    order = SlotPaymentOrder.objects.filter(order_id=order_id).first()
    if order is None:
        raise ValidationError('Unknown payment order.')
    if order.status == SlotPaymentOrder.PAID:
        return order  # already recorded (double submit, or the webhook got there first) - nothing more to do
    if not _verify_signature(order_id, payment_id, signature):
        SlotPaymentOrder.objects.filter(pk=order.pk).update(status=SlotPaymentOrder.FAILED,
                                                             payment_id=payment_id or '')
        raise ValidationError('Payment could not be verified. If money was deducted, it will be refunded '
                              'automatically by Razorpay; otherwise please try again.')
    with transaction.atomic():
        order = SlotPaymentOrder.objects.select_for_update().select_related('slot').get(pk=order.pk)
        if order.status == SlotPaymentOrder.PAID:
            return order
        return _finalise_order(order, payment_id)


def _finalise_order(order, payment_id):
    from .services import record_payment   # imported here: services.py already imports from this module's caller chain
    order.payment_id = payment_id
    order.status = SlotPaymentOrder.PAID
    order.save(update_fields=['payment_id', 'status', 'updated_at'])
    record_payment(order.slot, order.amount, method='online', reference=payment_id, user=None,
                   note=f'Paid online via Razorpay (order {order.order_id}).')
    return order


# --------------------------------------------------------------------------
# webhook (optional - safety net if the browser never calls verify_order)
# --------------------------------------------------------------------------
def verify_webhook_signature(raw_body: bytes, signature: str) -> bool:
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode('utf-8'), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@transaction.atomic
def handle_webhook_event(raw_body: bytes):
    """Called once the signature is already verified by the view. Idempotent - safe to call twice."""
    payload = json.loads(raw_body.decode('utf-8'))
    if payload.get('event') != 'payment.captured':
        return None
    entity = payload.get('payload', {}).get('payment', {}).get('entity', {})
    order_id, payment_id = entity.get('order_id'), entity.get('id')
    if not order_id or not payment_id:
        return None
    order = SlotPaymentOrder.objects.select_for_update().filter(order_id=order_id).first()
    if order is None or order.status == SlotPaymentOrder.PAID:
        return order
    return _finalise_order(order, payment_id)
