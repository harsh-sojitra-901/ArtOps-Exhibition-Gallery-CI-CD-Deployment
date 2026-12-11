import json
import logging

from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from . import payments
from .helpers import rate_limited
from .models import ArtistSlot

logger = logging.getLogger(__name__)


def _slot_or_404(token):
    slot = payments.slot_by_token(token)
    if slot is None:
        raise Http404
    return slot


@require_GET
def pay_page(request, token):
    slot = _slot_or_404(token)
    try:
        payments._keys()  # noqa: SLF001 - just a config presence check for the template, nothing is sent
        configured = True
    except payments.PaymentConfigError:
        configured = False
    return render(request, 'payments/pay.html', {'slot': slot, 'balance': slot.balance, 'configured': configured})


@require_POST
def create_order_view(request, token):
    slot = _slot_or_404(token)
    if rate_limited(request, f'payorder-{slot.pk}', limit=10, window=600):
        return JsonResponse({'error': 'Too many attempts. Please wait a few minutes and try again.'}, status=429)
    try:
        order = payments.create_order(slot)
    except payments.PaymentConfigError:
        logger.exception('Razorpay is not configured')
        return JsonResponse({'error': 'Online payment is not set up yet. Please contact the gallery.'}, status=503)
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)
    return JsonResponse(order)


@require_POST
def verify_order_view(request, token):
    slot = _slot_or_404(token)
    if rate_limited(request, f'payverify-{slot.pk}', limit=20, window=600):
        return JsonResponse({'error': 'Too many attempts. Please wait a few minutes and try again.'}, status=429)
    order_id = request.POST.get('razorpay_order_id', '')
    payment_id = request.POST.get('razorpay_payment_id', '')
    signature = request.POST.get('razorpay_signature', '')
    if not (order_id and payment_id and signature):
        return JsonResponse({'error': 'Missing payment details.'}, status=400)
    try:
        payments.verify_order(order_id, payment_id, signature)
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)
    slot = ArtistSlot.objects.get(pk=slot.pk)
    return JsonResponse({'ok': True, 'slot_status': slot.status})


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Optional safety net - configure this URL in the Razorpay dashboard if you want it.
    Always verifies the signature itself; never trusts the request without it."""
    signature = request.META.get('HTTP_X_RAZORPAY_SIGNATURE', '')
    if not payments.verify_webhook_signature(request.body, signature):
        return HttpResponse(status=400)
    try:
        payments.handle_webhook_event(request.body)
    except (ValueError, json.JSONDecodeError):
        return HttpResponse(status=400)
    except Exception:  # noqa: BLE001 - never let a webhook 500; log and ask Razorpay to retry instead
        logger.exception('razorpay webhook processing failed')
        return HttpResponse(status=500)
    return HttpResponse(status=200)


payments_urlpatterns = [
    path('pay/<str:token>/', pay_page, name='slot_pay_page'),
    path('pay/<str:token>/order/', create_order_view, name='slot_pay_create_order'),
    path('pay/<str:token>/verify/', verify_order_view, name='slot_pay_verify'),
    path('payments/webhook/razorpay/', razorpay_webhook, name='razorpay_webhook'),
]
