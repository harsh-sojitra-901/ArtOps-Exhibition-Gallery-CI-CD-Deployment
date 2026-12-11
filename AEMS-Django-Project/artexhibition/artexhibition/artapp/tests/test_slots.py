from datetime import timedelta
from decimal import Decimal

from django.core import mail
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone

from artapp import services
from artapp.models import (Artist, ArtistApplication, ArtistSlot, Artproducts, Payment)

from .base import BaseCase, make_image


def apply_payload(**kw):
    data = {
        'full_name': 'Meera Joshi', 'email': 'meera@example.com', 'mobnum': '9123456780', 'city': 'Surat',
        'bio': 'Self-taught painter, 8 years of practice.', 'portfolio_url': 'https://example.com/meera',
        'instagram': '@meera.art', 'agreed_terms': 'on',
        'sample_title_1': 'Monsoon', 'sample_image_1': make_image('a.jpg'), 'sample_dimension_1': '24x30 in',
        'sample_price_1': '8000', 'sample_description_1': 'Acrylic on canvas.',
        'sample_title_2': 'Dusk', 'sample_image_2': make_image('b.jpg', size=(30, 60)),
    }
    data.update(kw)
    return data


class ApplicationFlowTests(BaseCase):
    def submit(self, **kw):
        return self.client.post(reverse('apply'), apply_payload(**kw))

    def tick_all(self, app):
        for f in ArtistApplication.CHECKLIST_FIELDS:
            setattr(app, f, True)
        app.save()

    def test_public_application_creates_pending_application_with_samples(self):
        resp = self.submit()
        app = ArtistApplication.objects.get()
        self.assertRedirects(resp, reverse('apply_thanks', args=[app.reference]))
        self.assertEqual(app.status, 'pending')
        self.assertEqual(app.samples.count(), 2)
        self.assertTrue(app.reference.startswith('AP-'))
        self.assertEqual(len(mail.outbox), 1)  # confirmation to the applicant

    def test_application_validation(self):
        bad = [
            {'agreed_terms': ''}, {'email': 'nope'}, {'mobnum': '123'}, {'full_name': ''}, {'bio': ''},
            {'sample_title_1': '', 'sample_title_2': '', 'sample_image_1': '', 'sample_image_2': ''},  # no samples
            {'sample_title_1': ''},  # image without title
        ]
        for kw in bad:
            with self.subTest(kw=list(kw)):
                self.cache_reset()  # the rate limiter must not hide the validation result
                resp = self.client.post(reverse('apply'), apply_payload(**kw))
                self.assertEqual(resp.status_code, 200, 'form should be shown again with errors')
        self.assertEqual(ArtistApplication.objects.count(), 0)
        # sanity check: the same helper with no overrides IS accepted
        self.cache_reset()
        self.assertEqual(self.client.post(reverse('apply'), apply_payload()).status_code, 302)

    def test_one_open_application_per_email(self):
        self.submit()
        self.cache_reset()
        resp = self.submit(sample_image_1=make_image('c.jpg'), sample_image_2=make_image('d.jpg'))
        self.assertEqual(ArtistApplication.objects.count(), 1)
        self.assertEqual(resp.status_code, 200)

    def cache_reset(self):
        from django.core.cache import cache
        cache.clear()

    def test_apply_honeypot_and_rate_limit(self):
        self.submit(website='spam')
        self.assertEqual(ArtistApplication.objects.count(), 0)
        for i in range(3):
            self.submit(email=f'u{i}@example.com', sample_image_1=make_image(), sample_image_2=make_image())
        resp = self.submit(email='late@example.com', sample_image_1=make_image(), sample_image_2=make_image())
        self.assertEqual(resp.status_code, 429)

    def test_status_page_needs_reference_and_matching_email(self):
        self.submit()
        app = ArtistApplication.objects.get()
        app.public_note = 'Please share a short work-in-progress video.'
        app.status = 'info_needed'
        app.save()
        ok = self.client.post(reverse('apply_status'), {'reference': app.reference.lower(), 'email': 'MEERA@example.com'})
        self.assertContains(ok, 'More information needed')
        self.assertContains(ok, 'work-in-progress video')
        no = self.client.post(reverse('apply_status'), {'reference': app.reference, 'email': 'someone@else.com'})
        self.assertNotContains(no, 'work-in-progress video')
        self.assertNotContains(no, 'internal')

    def test_team_cannot_approve_until_every_check_is_ticked(self):
        self.submit()
        app = ArtistApplication.objects.get()
        self.login_team()
        resp = self.client.post(reverse('application_detail', args=[app.id]), {'action': 'approve', 'chk_identity': 'on'})
        app.refresh_from_db()
        self.assertEqual(app.status, 'pending')
        self.assertEqual(Artist.objects.count(), 0)
        self.assertEqual(self.client.get(reverse('application_detail', args=[app.id])).status_code, 200)

    def test_service_refuses_approval_without_checklist(self):
        self.submit()
        app = ArtistApplication.objects.get()
        with self.assertRaises(ValidationError):
            services.approve_application(app, self.team)

    def approve(self):
        self.submit()
        app = ArtistApplication.objects.get()
        self.login_team()
        form = {f: 'on' for f in ArtistApplication.CHECKLIST_FIELDS}
        self.client.post(reverse('application_detail', args=[app.id]), {**form, 'action': 'approve', 'public_note': 'Welcome!'})
        app.refresh_from_db()
        return app

    def test_approval_creates_verified_artist_and_hidden_artworks(self):
        app = self.approve()
        self.assertEqual(app.status, 'approved')
        artist = app.artist
        self.assertTrue(artist.is_verified)
        works = Artproducts.objects.filter(artist=artist)
        self.assertEqual(works.count(), 2)
        self.assertTrue(all(w.source == 'artist' and w.slot is None for w in works))
        self.assertEqual(works.get(title='Dusk').orientation, 'Portrait')  # detected from the image
        self.assertEqual(Artproducts.objects.public().count(), 0)  # nothing is public before a paid slot
        # approving twice does not duplicate anything
        services.approve_application(app, self.team)
        self.assertEqual(Artproducts.objects.filter(artist=artist).count(), 2)

    def test_reject_and_ask_for_info_notify_the_applicant(self):
        self.submit()
        app = ArtistApplication.objects.get()
        self.login_team()
        mail.outbox.clear()
        self.client.post(reverse('application_detail', args=[app.id]), {'action': 'info'})  # no message -> refused
        app.refresh_from_db()
        self.assertEqual(app.status, 'pending')
        self.client.post(reverse('application_detail', args=[app.id]), {'action': 'info', 'public_note': 'Need a video'})
        app.refresh_from_db()
        self.assertEqual(app.status, 'info_needed')
        self.client.post(reverse('application_detail', args=[app.id]), {'action': 'reject', 'public_note': 'Not original'})
        app.refresh_from_db()
        self.assertEqual(app.status, 'rejected')
        self.assertEqual(len(mail.outbox), 2)
        # a closed application cannot be approved afterwards
        form = {f: 'on' for f in ArtistApplication.CHECKLIST_FIELDS}
        self.client.post(reverse('application_detail', args=[app.id]), {**form, 'action': 'approve'})
        app.refresh_from_db()
        self.assertEqual(app.status, 'rejected')


class SlotLifecycleTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.artist_obj = self.artist()
        self.a1 = self.product('One', artist=self.artist_obj, source='artist')
        self.a2 = self.product('Two', artist=self.artist_obj, source='artist')
        self.a3 = self.product('Three', artist=self.artist_obj, source='artist')
        self.a4 = self.product('Four', artist=self.artist_obj, source='artist')
        self.plan_obj = self.plan(days=15, price='900', max_artworks=3)

    def test_unverified_artist_cannot_get_a_slot(self):
        stranger = self.artist('New', 'new@example.com', '9000000000', verified=False)
        with self.assertRaises(ValidationError):
            services.offer_slot(stranger, self.plan_obj)

    def test_inactive_plan_and_duplicate_offers_are_refused(self):
        services.offer_slot(self.artist_obj, self.plan_obj)
        with self.assertRaises(ValidationError):
            services.offer_slot(self.artist_obj, self.plan_obj)
        other = self.artist('Other', 'o@example.com', '9000000001')
        self.plan_obj.is_active = False
        self.plan_obj.save()
        with self.assertRaises(ValidationError):
            services.offer_slot(other, self.plan_obj)

    def test_offer_snapshots_the_plan(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        self.plan_obj.price = Decimal('5000')
        self.plan_obj.days = 99
        self.plan_obj.save()
        slot.refresh_from_db()
        self.assertEqual((slot.amount, slot.days), (Decimal('900.00'), 15))

    def test_partial_then_full_payment_activates_the_slot(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(slot, '400', 'upi', 'TXN1', self.admin)
        slot.refresh_from_db()
        self.assertEqual(slot.status, 'offered')
        self.assertEqual(slot.balance, Decimal('500'))
        self.assertEqual(Artproducts.objects.public().count(), 0)
        services.record_payment(slot, '500', 'bank', 'TXN2', self.admin)
        slot.refresh_from_db()
        self.assertEqual(slot.status, 'active')
        self.assertAlmostEqual((slot.end_date - slot.start_date).days, 15, delta=1)
        # only max_artworks (3) go live, in the order they were created
        self.assertEqual(sorted(Artproducts.objects.public().values_list('title', flat=True)), ['One', 'Three', 'Two'])

    def test_overpayment_and_zero_payment_are_refused(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        for amount in ('901', '0', '-5'):
            with self.assertRaises(ValidationError):
                services.record_payment(slot, amount, 'cash')
        self.assertEqual(Payment.objects.count(), 0)

    def test_payment_through_the_panel(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        self.login_admin()
        self.assertEqual(self.client.get(reverse('slot_detail', args=[slot.id])).status_code, 200)
        self.client.post(reverse('slot_pay', args=[slot.id]), {'amount': '900', 'method': 'upi', 'reference': 'T9', 'note': ''})
        slot.refresh_from_db()
        self.assertEqual(slot.status, 'active')
        self.assertEqual(self.client.get(reverse('payments_list')).status_code, 200)
        self.assertEqual(self.client.get(reverse('slots_list'), {'status': 'active'}).status_code, 200)
        # the artist's art is visible on the public site now
        self.client.logout()
        self.assertContains(self.client.get(reverse('art_product_list')), 'One')

    def test_artwork_added_later_joins_a_running_slot_until_it_is_full(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        Artproducts.objects.filter(artist=self.artist_obj).delete()
        services.record_payment(slot, '900', 'upi')
        self.product('Late 1', artist=self.artist_obj, source='artist')
        services.attach_to_running_slot(self.artist_obj)
        self.assertEqual(slot.artworks.count(), 1)

    def test_expired_slot_hides_art_immediately_and_command_cleans_up(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(slot, '900', 'upi')
        self.assertEqual(Artproducts.objects.public().count(), 3)
        ArtistSlot.objects.filter(pk=slot.pk).update(end_date=timezone.now() - timedelta(hours=1))
        self.assertEqual(Artproducts.objects.public().count(), 0)  # before the command even runs
        mail.outbox.clear()
        call_command('expire_slots')
        slot.refresh_from_db()
        self.assertEqual(slot.status, 'expired')
        self.assertEqual(len(mail.outbox), 1)
        call_command('expire_slots')  # idempotent
        self.assertEqual(len(mail.outbox), 1)

    def test_reminder_is_sent_once(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(slot, '900', 'upi')
        ArtistSlot.objects.filter(pk=slot.pk).update(end_date=timezone.now() + timedelta(days=2))
        mail.outbox.clear()
        call_command('expire_slots')
        call_command('expire_slots')
        self.assertEqual(len(mail.outbox), 1)

    def test_renewal_reattaches_artworks_to_the_new_slot(self):
        first = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(first, '900', 'upi')
        ArtistSlot.objects.filter(pk=first.pk).update(end_date=timezone.now() - timedelta(hours=1))
        call_command('expire_slots')
        second = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(second, '900', 'upi')
        self.assertEqual(Artproducts.objects.public().count(), 3)
        self.assertTrue(all(a.slot_id == second.id for a in Artproducts.objects.public()))

    def test_cancelling_a_running_slot_hides_the_art(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        services.record_payment(slot, '900', 'upi')
        services.cancel_slot(slot)
        self.assertEqual(Artproducts.objects.public().count(), 0)
        with self.assertRaises(ValidationError):
            services.record_payment(slot, '1', 'cash')

    def test_slot_with_payments_cannot_be_deleted_via_plan_delete(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        self.login_admin()
        self.client.post(reverse('plan_delete', args=[self.plan_obj.id]))
        self.plan_obj.refresh_from_db()  # still exists (PROTECT) and no crash
        self.assertEqual(self.client.get(reverse('slot_detail', args=[slot.id])).status_code, 200)

    def test_offer_through_the_panel_requires_an_approved_application(self):
        app = ArtistApplication.objects.create(full_name='X', email='x@example.com', mobnum='9111111111', bio='b')
        self.login_admin()
        self.client.post(reverse('application_offer', args=[app.id]), {'plan': self.plan_obj.id})
        self.assertEqual(ArtistSlot.objects.count(), 0)
        app.artist = self.artist_obj
        app.save()
        self.client.post(reverse('application_offer', args=[app.id]), {'plan': self.plan_obj.id})
        self.assertEqual(ArtistSlot.objects.count(), 1)

    def test_artist_listing_added_in_panel_attaches_to_running_slot(self):
        slot = services.offer_slot(self.artist_obj, self.plan_obj)
        Artproducts.objects.filter(artist=self.artist_obj).delete()
        services.record_payment(slot, '900', 'upi')
        self.login_admin()
        self.client.post(reverse('add_artproduct'), {
            'title': 'Panel add', 'images': make_image(), 'dimension': '1x1', 'orientation': 'Square', 'size': 'Small',
            'sellingprice': '10', 'description': 'd', 'source': 'artist', 'artist': self.artist_obj.id})
        self.assertEqual(Artproducts.objects.public().filter(title='Panel add').count(), 1)
