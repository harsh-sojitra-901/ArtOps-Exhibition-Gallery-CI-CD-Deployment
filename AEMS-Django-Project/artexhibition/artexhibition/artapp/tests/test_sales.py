from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from artapp import sales
from artapp.models import (Artist, ArtistSlot, Artproducts, Enquiry, EnquiryMessage, Sale, SlotPlan)


@override_settings(
    TEAM_NOTIFY_EMAIL='team@example.com', DEFAULT_FROM_EMAIL='noreply@example.com',
    SITE_URL='http://testserver', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
)
class SalesFlowTests(TestCase):
    def setUp(self):
        self.artist = Artist.objects.create(name='Asha', mobnum='9000000001', email='asha@example.com', is_verified=True)
        self.plan = SlotPlan.objects.create(name='Starter', days=30, price=500, max_artworks=3,
                                            commission_percent=Decimal('10.00'))
        now = timezone.now()
        self.slot = ArtistSlot.objects.create(
            artist=self.artist, plan=self.plan, days=30, amount=500, max_artworks=3,
            commission_percent=Decimal('10.00'), status=ArtistSlot.ACTIVE,
            start_date=now - timedelta(days=1), end_date=now + timedelta(days=29),
        )
        self.art = self._art('Sunrise', source=Artproducts.SOURCE_ARTIST, slot=self.slot)

    def _art(self, title, **kw):
        data = dict(title=title, images='artpics/images/x.jpg', dimension='10x10', orientation='Square',
                    size='Small', sellingprice=Decimal('10000'), description='d', artist=self.artist)
        data.update(kw)
        return Artproducts.objects.create(**data)

    def _enquiry(self, art=None, name='Ravi', email='ravi@example.com'):
        return Enquiry.objects.create(prod_id=art or self.art, fullname=name, email=email,
                                      mobnum='9111111111', message='Is it available?')

    # ---------------- routing ----------------
    def test_artist_art_is_routed_to_the_artist(self):
        enq = self._enquiry()
        self.assertTrue(sales.route_enquiry(enq))
        enq.refresh_from_db()
        self.assertEqual(enq.artist_status, Enquiry.ARTIST_NEW)
        self.assertTrue(enq.access_token and enq.buyer_token and enq.access_token != enq.buyer_token)
        self.assertEqual(EnquiryMessage.objects.filter(enquiry=enq).count(), 1)
        recipients = [r for m in mail.outbox for r in m.to]
        self.assertIn('asha@example.com', recipients)
        self.assertIn('ravi@example.com', recipients)

    def test_house_art_stays_with_admin(self):
        house = self._art('House piece', source=Artproducts.SOURCE_HOUSE, artist=None)
        enq = self._enquiry(house)
        self.assertFalse(sales.route_enquiry(enq))
        enq.refresh_from_db()
        self.assertEqual(enq.artist_status, Enquiry.ARTIST_NONE)
        self.assertEqual(enq.access_token, '')

    # ---------------- reserve ----------------
    def test_accept_reserves_art_and_closes_other_enquiries(self):
        e1, e2 = self._enquiry(), self._enquiry(name='Mina', email='mina@example.com')
        sales.route_enquiry(e1)
        sales.route_enquiry(e2)
        sales.accept_enquiry(e1)
        self.art.refresh_from_db()
        e1.refresh_from_db()
        e2.refresh_from_db()
        self.assertEqual(self.art.display_sale_status, 'reserved')
        self.assertFalse(self.art.can_enquire)
        self.assertEqual(e1.artist_status, Enquiry.ARTIST_ACCEPTED)
        self.assertEqual(e2.artist_status, Enquiry.ARTIST_CLOSED)
        with self.assertRaises(ValidationError):
            sales.accept_enquiry(e2)

    def test_expired_hold_counts_as_available_and_is_released(self):
        e1 = self._enquiry()
        sales.route_enquiry(e1)
        sales.accept_enquiry(e1)
        Artproducts.objects.filter(pk=self.art.pk).update(reserved_until=timezone.now() - timedelta(hours=1))
        self.art.refresh_from_db()
        self.assertTrue(self.art.can_enquire)
        self.assertIn(self.art, Artproducts.objects.enquirable())
        self.assertEqual(sales.release_expired_reservations(), 1)
        self.art.refresh_from_db()
        self.assertEqual(self.art.sale_status, Artproducts.SALE_AVAILABLE)
        e1.refresh_from_db()
        self.assertEqual(e1.artist_status, Enquiry.ARTIST_CLOSED)

    def test_decline_releases_a_held_art(self):
        e1 = self._enquiry()
        sales.route_enquiry(e1)
        sales.accept_enquiry(e1)
        sales.decline_enquiry(e1)
        self.art.refresh_from_db()
        self.assertTrue(self.art.can_enquire)

    # ---------------- sale ----------------
    def _reported(self, price='10000'):
        enq = self._enquiry()
        sales.route_enquiry(enq)
        sales.accept_enquiry(enq)
        return enq, sales.report_sale(enq, Decimal(price))

    def test_cannot_report_before_accepting(self):
        enq = self._enquiry()
        sales.route_enquiry(enq)
        with self.assertRaises(ValidationError):
            sales.report_sale(enq, Decimal('100'))

    def test_report_sale_uses_the_slot_rate_and_makes_art_pending(self):
        enq, sale = self._reported()
        self.assertEqual(sale.commission_percent, Decimal('10.00'))
        self.assertEqual(sale.commission_amount, Decimal('1000.00'))
        self.assertEqual(sale.artist_amount, Decimal('9000.00'))
        self.art.refresh_from_db()
        self.assertEqual(self.art.sale_status, Artproducts.SALE_PENDING)
        self.assertEqual(self.art.display_sale_status, 'reserved')
        self.assertNotIn(self.art, Artproducts.objects.sold())

    def test_rate_is_frozen_when_the_plan_changes_later(self):
        self.plan.commission_percent = Decimal('50')
        self.plan.save()
        enq, sale = self._reported()
        self.assertEqual(sale.commission_percent, Decimal('10.00'))

    def test_second_sale_for_same_art_is_refused(self):
        enq, sale = self._reported()
        with self.assertRaises(ValidationError):
            sales.report_sale(enq, Decimal('5'))

    def test_buyer_confirmation_marks_art_sold(self):
        enq, sale = self._reported()
        sales.buyer_respond(sale, True)
        sale.refresh_from_db()
        self.art.refresh_from_db()
        self.assertEqual(sale.status, Sale.CONFIRMED)
        self.assertEqual(sale.confirmed_by, 'buyer')
        self.assertIsNotNone(sale.commission_due_on)
        self.assertEqual(self.art.sale_status, Artproducts.SALE_SOLD)
        self.assertIn(self.art, Artproducts.objects.sold())
        self.assertNotIn(self.art, Artproducts.objects.available())
        self.assertIn(self.art, Artproducts.objects.public())   # detail page still opens

    def test_sold_art_stays_in_sold_section_after_the_slot_expires(self):
        enq, sale = self._reported()
        sales.buyer_respond(sale, True)
        ArtistSlot.objects.filter(pk=self.slot.pk).update(status=ArtistSlot.EXPIRED,
                                                          end_date=timezone.now() - timedelta(days=1))
        self.assertIn(self.art, Artproducts.objects.sold())

    def test_dispute_then_admin_fixes_the_price(self):
        enq, sale = self._reported('10000')
        sales.buyer_respond(sale, False, 'We agreed 8000')
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.DISPUTED)
        sales.admin_confirm_sale(sale, 'admin', Decimal('8000'))
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.CONFIRMED)
        self.assertEqual(sale.commission_amount, Decimal('800.00'))

    def test_admin_cancel_makes_art_available_again(self):
        enq, sale = self._reported()
        sales.buyer_respond(sale, False, 'Not me')
        sales.admin_cancel_sale(sale, 'admin')
        self.art.refresh_from_db()
        self.assertEqual(self.art.sale_status, Artproducts.SALE_AVAILABLE)
        self.assertTrue(self.art.can_enquire)

    # ---------------- commission ----------------
    def test_commission_paid_and_overdue_rules(self):
        enq, sale = self._reported()
        sales.buyer_respond(sale, True)
        sale.refresh_from_db()
        self.assertFalse(sales.artist_has_overdue_commission(self.artist))
        Sale.objects.filter(pk=sale.pk).update(commission_due_on=timezone.localdate() - timedelta(days=1))
        self.assertTrue(sales.artist_has_overdue_commission(self.artist))
        self.assertEqual(sales.notify_overdue_commissions(), 1)
        self.assertEqual(sales.notify_overdue_commissions(), 0)   # only once
        sale.refresh_from_db()
        sales.mark_commission_paid(sale, 'admin', 'UTR123')
        sale.refresh_from_db()
        self.assertEqual(sale.status, Sale.COMMISSION_PAID)
        self.assertFalse(sales.artist_has_overdue_commission(self.artist))
        with self.assertRaises(ValidationError):
            sales.mark_commission_paid(sale, 'admin')

    # ---------------- secret-link pages ----------------
    def test_bad_token_is_404(self):
        self.assertEqual(self.client.get(reverse('artist_thread', args=['x' * 40])).status_code, 404)
        self.assertEqual(self.client.get(reverse('buyer_thread', args=['short'])).status_code, 404)

    def test_buyer_link_cannot_open_the_artist_page(self):
        enq = self._enquiry()
        sales.route_enquiry(enq)
        enq.refresh_from_db()
        self.assertEqual(self.client.get(reverse('artist_thread', args=[enq.buyer_token])).status_code, 404)

    def test_buyer_contact_is_hidden_from_the_artist_until_accepted(self):
        enq = self._enquiry()
        sales.route_enquiry(enq)
        enq.refresh_from_db()
        url = reverse('artist_thread', args=[enq.access_token])
        self.assertNotContains(self.client.get(url), '9111111111')
        sales.accept_enquiry(enq)
        self.assertContains(self.client.get(url), '9111111111')

    def test_artist_can_accept_through_the_page(self):
        enq = self._enquiry()
        sales.route_enquiry(enq)
        enq.refresh_from_db()
        self.client.post(reverse('artist_thread', args=[enq.access_token]), {'action': 'accept'})
        enq.refresh_from_db()
        self.assertEqual(enq.artist_status, Enquiry.ARTIST_ACCEPTED)
