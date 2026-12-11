import hashlib
import hmac
import json
from django.conf import settings
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse

from artapp import payments
from artapp.models import Artist, ArtistSlot, Payment, SlotPaymentOrder, SlotPlan


@override_settings(
    RAZORPAY_KEY_ID='rzp_test_dummy', RAZORPAY_KEY_SECRET='dummy_secret',
    TEAM_NOTIFY_EMAIL='team@example.com', DEFAULT_FROM_EMAIL='noreply@example.com',
    SITE_URL='http://testserver', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class SlotFeePaymentTests(TestCase):
    def setUp(self):
        cache.clear()
        self.artist = Artist.objects.create(name='Asha', mobnum='9000000001', email='asha@example.com', is_verified=True)
        self.plan = SlotPlan.objects.create(name='Starter', days=30, price=Decimal('500.00'), max_artworks=3)
        self.slot = ArtistSlot.objects.create(artist=self.artist, plan=self.plan, days=30,
                                              amount=Decimal('500.00'), max_artworks=3)

     def test_debug_razorpay_settings(self):
        from django.conf import settings

        print("SETTINGS MODULE:", settings.SETTINGS_MODULE)
        print("RAZORPAY KEY ID:", repr(settings.RAZORPAY_KEY_ID))
        print("RAZORPAY SECRET SET:", bool(settings.RAZORPAY_KEY_SECRET))
        print("PAYMENTS MODULE:", payments.__file__)

        self.assertEqual(settings.RAZORPAY_KEY_ID, 'rzp_test_dummy')
        self.assertEqual(settings.RAZORPAY_KEY_SECRET, 'dummy_secret')

    # ---------------- model plumbing ----------------
    def test_slot_gets_a_unique_payment_token_on_save(self):
        self.assertTrue(self.slot.payment_token)
        other = ArtistSlot.objects.create(artist=self.artist, plan=self.plan, days=30,
                                          amount=Decimal('500.00'), max_artworks=3)
        self.assertNotEqual(self.slot.payment_token, other.payment_token)

    # ---------------- create_order ----------------
    def test_create_order_without_keys_raises_config_error(self):
        with override_settings(RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET=''):
            with self.assertRaises(payments.PaymentConfigError):
                payments.create_order(self.slot)

    def test_create_order_rejects_a_slot_that_is_not_offered(self):
        self.slot.status = ArtistSlot.ACTIVE
        self.slot.save()
        with self.assertRaises(ValidationError):
            payments.create_order(self.slot)

    @mock.patch('artapp.payments._client')
    def test_create_order_success(self, mock_client):
        mock_client.return_value.order.create.return_value = {'id': 'order_test123'}
        result = payments.create_order(self.slot)

        self.assertEqual(result['order_id'], 'order_test123')
        self.assertEqual(result['amount_paise'], 50000)
        self.assertEqual(result['key_id'], 'rzp_test_dummy')

        order = SlotPaymentOrder.objects.get(order_id='order_test123')
        self.assertEqual(order.slot, self.slot)
        self.assertEqual(order.amount, Decimal('500.00'))
        self.assertEqual(order.status, SlotPaymentOrder.CREATED)

        sent_amount = mock_client.return_value.order.create.call_args[0][0]['amount']
        self.assertEqual(sent_amount, 50000)

    @mock.patch('artapp.payments._client')
    def test_create_order_uses_the_remaining_balance_after_a_part_payment(self, mock_client):
        Payment.objects.create(slot=self.slot, amount=Decimal('166.67'), method='cash')
        mock_client.return_value.order.create.return_value = {'id': 'order_partial'}
        result = payments.create_order(self.slot)
        self.assertEqual(Decimal(result['amount']), Decimal('333.33'))
        self.assertEqual(result['amount_paise'], 33333)

    @mock.patch('artapp.payments._client')
    def test_create_order_wraps_a_gateway_failure(self, mock_client):
        mock_client.return_value.order.create.side_effect = RuntimeError('network blip')
        with self.assertRaises(ValidationError):
            payments.create_order(self.slot)
        self.assertEqual(SlotPaymentOrder.objects.count(), 0)

    # ---------------- verify_order ----------------
    def _order(self, order_id='order_abc'):
        return SlotPaymentOrder.objects.create(slot=self.slot, amount=self.slot.balance, order_id=order_id)

    def test_verify_order_unknown_id(self):
        with self.assertRaises(ValidationError):
            payments.verify_order('does-not-exist', 'pay_1', 'sig_1')

    @mock.patch('artapp.payments._verify_signature', return_value=True)
    def test_verify_order_success_activates_the_slot(self, _mock_verify):
        order = self._order()
        payments.verify_order(order.order_id, 'pay_1', 'sig_1')

        order.refresh_from_db()
        self.slot.refresh_from_db()
        self.assertEqual(order.status, SlotPaymentOrder.PAID)
        self.assertEqual(order.payment_id, 'pay_1')
        self.assertEqual(self.slot.status, ArtistSlot.ACTIVE)

        payment = Payment.objects.get(reference='pay_1')
        self.assertEqual(payment.method, 'online')
        self.assertEqual(payment.amount, Decimal('500.00'))
        self.assertIsNone(payment.received_by)

    @mock.patch('artapp.payments._verify_signature', return_value=False)
    def test_verify_order_bad_signature_marks_the_order_failed(self, _mock_verify):
        order = self._order()
        with self.assertRaises(ValidationError):
            payments.verify_order(order.order_id, 'pay_1', 'bad-sig')
        order.refresh_from_db()
        self.assertEqual(order.status, SlotPaymentOrder.FAILED)
        self.assertEqual(Payment.objects.count(), 0)
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.status, ArtistSlot.OFFERED)

    @mock.patch('artapp.payments._verify_signature', return_value=True)
    def test_verify_order_is_idempotent(self, _mock_verify):
        order = self._order()
        payments.verify_order(order.order_id, 'pay_1', 'sig_1')
        payments.verify_order(order.order_id, 'pay_1', 'sig_1')  # e.g. a double click, or the webhook racing the callback
        self.assertEqual(Payment.objects.filter(reference='pay_1').count(), 1)

    @mock.patch('artapp.payments._verify_signature', return_value=True)
    def test_partial_payment_does_not_activate_the_slot(self, _mock_verify):
        order = SlotPaymentOrder.objects.create(slot=self.slot, amount=Decimal('200.00'), order_id='order_partial')
        payments.verify_order(order.order_id, 'pay_1', 'sig_1')
        self.slot.refresh_from_db()
        self.assertEqual(self.slot.status, ArtistSlot.OFFERED)
        self.assertEqual(self.slot.balance, Decimal('300.00'))

    # ---------------- webhook ----------------
    def _signed_body(self, payload, secret='whsec_test'):
        raw = json.dumps(payload).encode('utf-8')
        sig = hmac.new(secret.encode('utf-8'), raw, hashlib.sha256).hexdigest()
        return raw, sig

    def test_verify_webhook_signature(self):
        raw, sig = self._signed_body({'a': 1})
        with override_settings(RAZORPAY_WEBHOOK_SECRET='whsec_test'):
            self.assertTrue(payments.verify_webhook_signature(raw, sig))
            self.assertFalse(payments.verify_webhook_signature(raw, 'wrong'))
        with override_settings(RAZORPAY_WEBHOOK_SECRET=''):
            self.assertFalse(payments.verify_webhook_signature(raw, sig))

    def test_handle_webhook_event_records_the_payment(self):
        order = self._order('order_wh')
        payload = {'event': 'payment.captured',
                   'payload': {'payment': {'entity': {'id': 'pay_wh', 'order_id': 'order_wh'}}}}
        payments.handle_webhook_event(json.dumps(payload).encode('utf-8'))
        order.refresh_from_db()
        self.assertEqual(order.status, SlotPaymentOrder.PAID)
        self.assertEqual(Payment.objects.filter(reference='pay_wh').count(), 1)

        # a second delivery of the same event must not double-charge
        payments.handle_webhook_event(json.dumps(payload).encode('utf-8'))
        self.assertEqual(Payment.objects.filter(reference='pay_wh').count(), 1)

    def test_handle_webhook_event_ignores_other_events(self):
        self._order('order_ignore')
        payload = {'event': 'payment.failed', 'payload': {}}
        self.assertIsNone(payments.handle_webhook_event(json.dumps(payload).encode('utf-8')))
        self.assertEqual(Payment.objects.count(), 0)


@override_settings(
    RAZORPAY_KEY_ID='rzp_test_dummy', RAZORPAY_KEY_SECRET='dummy_secret',
    SITE_URL='http://testserver',
)
class PaymentViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.artist = Artist.objects.create(name='Asha', mobnum='9000000001', email='asha@example.com', is_verified=True)
        self.plan = SlotPlan.objects.create(name='Starter', days=30, price=Decimal('500.00'), max_artworks=3)
        self.slot = ArtistSlot.objects.create(artist=self.artist, plan=self.plan, days=30,
                                              amount=Decimal('500.00'), max_artworks=3)

    def test_unknown_token_is_404(self):
        self.assertEqual(self.client.get(reverse('slot_pay_page', args=['x' * 40])).status_code, 404)

    def test_pay_page_shows_the_balance(self):
        resp = self.client.get(reverse('slot_pay_page', args=[self.slot.payment_token]))
        self.assertContains(resp, '500')

    def test_pay_page_flags_missing_configuration(self):
        with override_settings(RAZORPAY_KEY_ID='', RAZORPAY_KEY_SECRET=''):
            resp = self.client.get(reverse('slot_pay_page', args=[self.slot.payment_token]))
        self.assertFalse(resp.context['configured'])

    @mock.patch('artapp.views_payment.payments.create_order')
    def test_create_order_view_returns_order_payload(self, mock_create):
        mock_create.return_value = {'key_id': 'rzp_test_dummy', 'order_id': 'order_1', 'amount_paise': 50000,
                                    'amount': '500.00', 'currency': 'INR', 'name': 'AEMS', 'description': 'x',
                                    'prefill_name': 'Asha', 'prefill_email': 'asha@example.com', 'prefill_contact': ''}
        resp = self.client.post(reverse('slot_pay_create_order', args=[self.slot.payment_token]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['order_id'], 'order_1')

    @mock.patch('artapp.views_payment.payments.create_order')
    def test_create_order_view_reports_a_validation_error(self, mock_create):
        mock_create.side_effect = ValidationError('Nothing is due on this slot.')
        resp = self.client.post(reverse('slot_pay_create_order', args=[self.slot.payment_token]))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('error', resp.json())

    @mock.patch('artapp.views_payment.payments.create_order')
    def test_create_order_view_reports_missing_configuration(self, mock_create):
        mock_create.side_effect = payments.PaymentConfigError('not configured')
        resp = self.client.post(reverse('slot_pay_create_order', args=[self.slot.payment_token]))
        self.assertEqual(resp.status_code, 503)

    def test_create_order_view_is_rate_limited(self):
        with mock.patch('artapp.views_payment.payments.create_order', return_value={
            'key_id': 'k', 'order_id': 'o', 'amount_paise': 1, 'amount': '0.01', 'currency': 'INR',
            'name': 'AEMS', 'description': '', 'prefill_name': '', 'prefill_email': '', 'prefill_contact': '',
        }):
            url = reverse('slot_pay_create_order', args=[self.slot.payment_token])
            for _ in range(10):
                self.assertEqual(self.client.post(url).status_code, 200)
            self.assertEqual(self.client.post(url).status_code, 429)

    def test_verify_view_requires_all_fields(self):
        resp = self.client.post(reverse('slot_pay_verify', args=[self.slot.payment_token]), {'razorpay_order_id': 'o'})
        self.assertEqual(resp.status_code, 400)

    @mock.patch('artapp.views_payment.payments.verify_order')
    def test_verify_view_success(self, mock_verify):
        resp = self.client.post(reverse('slot_pay_verify', args=[self.slot.payment_token]), {
            'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'pay_1', 'razorpay_signature': 'sig_1',
        })
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()['ok'])
        mock_verify.assert_called_once_with('order_1', 'pay_1', 'sig_1')

    @mock.patch('artapp.views_payment.payments.verify_order')
    def test_verify_view_reports_a_validation_error(self, mock_verify):
        mock_verify.side_effect = ValidationError('Payment could not be verified.')
        resp = self.client.post(reverse('slot_pay_verify', args=[self.slot.payment_token]), {
            'razorpay_order_id': 'order_1', 'razorpay_payment_id': 'pay_1', 'razorpay_signature': 'bad',
        })
        self.assertEqual(resp.status_code, 400)

    # ---------------- webhook endpoint ----------------
    def _signed(self, payload, secret='whsec_test'):
        raw = json.dumps(payload).encode('utf-8')
        sig = hmac.new(secret.encode('utf-8'), raw, hashlib.sha256).hexdigest()
        return raw, sig

    def test_webhook_rejects_a_bad_signature(self):
        raw, _ = self._signed({'event': 'payment.captured'})
        with override_settings(RAZORPAY_WEBHOOK_SECRET='whsec_test'):
            resp = self.client.generic('POST', reverse('razorpay_webhook'), data=raw,
                                       content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE='wrong')
        self.assertEqual(resp.status_code, 400)

    def test_webhook_accepts_a_correctly_signed_payment(self):
        order = SlotPaymentOrder.objects.create(slot=self.slot, amount=self.slot.balance, order_id='order_wh2')
        payload = {'event': 'payment.captured',
                   'payload': {'payment': {'entity': {'id': 'pay_wh2', 'order_id': 'order_wh2'}}}}
        raw, sig = self._signed(payload)
        with override_settings(RAZORPAY_WEBHOOK_SECRET='whsec_test'):
            resp = self.client.generic('POST', reverse('razorpay_webhook'), data=raw,
                                       content_type='application/json', HTTP_X_RAZORPAY_SIGNATURE=sig)
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, SlotPaymentOrder.PAID)
