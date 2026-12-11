from datetime import timedelta

from django.urls import reverse
from django.utils import timezone

from artapp.models import (ArtistSlot, Arttype, Enquiry, MasterArtist, MasterArtwork, Page)

from .base import BaseCase, make_image


class PublicPageTests(BaseCase):
    def test_all_public_pages_render_on_an_empty_database(self):
        for name in ['index', 'aboutus', 'contactus', 'art_product_list', 'masters_list', 'apply', 'apply_status']:
            with self.subTest(name=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_pages_render_with_content(self):
        Page.objects.create(pagetitle='AEMS', address='Ahmedabad', aboutus='About', email='a@b.com', mobilenumber='+91 99999 99999')
        artist = self.artist()
        t = Arttype.objects.create(arttype='Oil')
        p = self.product(artist=artist, arttype=t)
        m = MasterArtist.objects.create(name='Vermeer', born_year=1632, died_year=1675)
        w = MasterArtwork.objects.create(master=m, title='Milkmaid', year_text='c. 1658')
        for url in [reverse('index'), reverse('aboutus'), reverse('contactus'), reverse('art_product_list'),
                    reverse('view_singleproduct', args=[p.id]), reverse('arttype_detail', args=[t.id]),
                    reverse('enquiry', args=[p.id]), reverse('masters_list'), reverse('master_work', args=[w.id])]:
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)

    def test_unknown_ids_return_404_not_500(self):
        for url in [reverse('view_singleproduct', args=[9999]), reverse('arttype_detail', args=[9999]),
                    reverse('enquiry', args=[9999]), reverse('master_work', args=[9999]),
                    reverse('thank_you', args=[123456789]), '/does-not-exist/']:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_non_numeric_id_is_404(self):
        self.assertEqual(self.client.get('/ViewSingleProduct/abc').status_code, 404)

    def test_nav_highlights_only_the_current_page(self):
        html = self.client.get(reverse('aboutus')).content.decode()
        self.assertEqual(html.count('menu-active'), 1)
        self.assertEqual(html.count('id="header"'), 1)

    def test_filters_and_sorting(self):
        a = self.product(title='Alpha Sky', price='100')
        b = self.product(title='Beta Sea', price='500')
        resp = self.client.get(reverse('art_product_list'), {'q': 'alpha'})
        self.assertContains(resp, 'Alpha Sky')
        self.assertNotContains(resp, 'Beta Sea')
        resp = self.client.get(reverse('art_product_list'), {'min_price': '300'})
        self.assertContains(resp, 'Beta Sea')
        self.assertNotContains(resp, 'Alpha Sky')
        # garbage input must not crash
        for params in ({'min_price': 'abc'}, {'arttype': 'x'}, {'sort': '; drop table'}, {'page': 'zzz'}):
            self.assertEqual(self.client.get(reverse('art_product_list'), params).status_code, 200)

    def test_hidden_artwork_is_not_reachable_anywhere(self):
        artist = self.artist()
        sample = self.product(title='Secret', artist=artist, source='artist', status='sample')
        waiting = self.product(title='Waiting for slot', artist=artist, source='artist', status='approved')
        for p in (sample, waiting):
            self.assertEqual(self.client.get(reverse('view_singleproduct', args=[p.id])).status_code, 404)
            self.assertEqual(self.client.get(reverse('enquiry', args=[p.id])).status_code, 404)
        self.assertNotContains(self.client.get(reverse('art_product_list')), 'Waiting for slot')
        self.assertNotContains(self.client.get(reverse('index')), 'Waiting for slot')


class EnquiryTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.p = self.product()
        self.data = {'prod_id': self.p.id, 'fullname': 'Asha Patel', 'email': 'asha@example.com',
                     'mobnum': '9876543210', 'message': 'Is this still available?'}

    def test_valid_enquiry_is_saved_and_gets_a_unique_number(self):
        resp = self.client.post(reverse('enquiry_details'), self.data)
        enq = Enquiry.objects.get()
        self.assertRedirects(resp, reverse('thank_you', args=[enq.enquirynumber]))
        self.assertEqual(enq.prod_id, self.p)
        self.assertEqual(enq.status, '')
        self.assertEqual(self.client.get(reverse('thank_you', args=[enq.enquirynumber])).status_code, 200)

    def test_invalid_input_is_rejected_and_page_still_renders_the_product(self):
        for bad in ({'mobnum': 'abc'}, {'email': 'not-an-email'}, {'fullname': ''}, {'message': 'hi'}):
            with self.subTest(bad=bad):
                resp = self.client.post(reverse('enquiry_details'), {**self.data, **bad})
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, self.p.title)
        self.assertEqual(Enquiry.objects.count(), 0)

    def test_honeypot_blocks_bots(self):
        self.client.post(reverse('enquiry_details'), {**self.data, 'website': 'http://spam'})
        self.assertEqual(Enquiry.objects.count(), 0)

    def test_rate_limit(self):
        for _ in range(5):
            self.client.post(reverse('enquiry_details'), self.data)
        resp = self.client.post(reverse('enquiry_details'), self.data)
        self.assertEqual(resp.status_code, 429)
        self.assertEqual(Enquiry.objects.count(), 5)

    def test_get_on_enquiry_endpoint_redirects(self):
        self.assertEqual(self.client.get(reverse('enquiry_details')).status_code, 302)

    def test_enquiry_for_missing_product_is_404(self):
        self.assertEqual(self.client.post(reverse('enquiry_details'), {**self.data, 'prod_id': 999}).status_code, 404)

    def test_admin_can_answer_enquiry_and_deleted_product_does_not_break_page(self):
        self.client.post(reverse('enquiry_details'), self.data)
        enq = Enquiry.objects.get()
        self.login_admin()
        self.assertEqual(self.client.get(reverse('view-enquiry', args=[enq.id])).status_code, 200)
        resp = self.client.post(reverse('update-enquiry-remark'), {'enq_id': enq.id, 'remark': 'Replied by phone'})
        self.assertEqual(resp.status_code, 302)
        enq.refresh_from_db()
        self.assertEqual(enq.status, 'Answered')
        self.assertIsNotNone(enq.remark_date)
        # deleting the artwork keeps the enquiry (it used to cascade-delete it)
        self.p.delete()
        enq.refresh_from_db()
        self.assertIsNone(enq.prod_id)
        self.assertEqual(self.client.get(reverse('view-enquiry', args=[enq.id])).status_code, 200)

    def test_remark_cannot_be_blank_and_search_works(self):
        self.client.post(reverse('enquiry_details'), self.data)
        enq = Enquiry.objects.get()
        self.login_admin()
        self.client.post(reverse('update-enquiry-remark'), {'enq_id': enq.id, 'remark': '   '})
        enq.refresh_from_db()
        self.assertEqual(enq.status, '')
        resp = self.client.get(reverse('search_enquiry'), {'query': 'Asha'})
        self.assertContains(resp, 'Asha Patel')
        self.assertEqual(self.client.get(reverse('search_enquiry')).status_code, 200)


class CatalogueModelTests(BaseCase):
    def test_reference_numbers_are_unique_and_generated(self):
        numbers = {self.product(title=f'T{i}').referencenumber for i in range(15)}
        self.assertEqual(len(numbers), 15)
        self.assertTrue(all(100000000 <= n <= 999999999 for n in numbers))

    def test_public_queryset_rules(self):
        artist = self.artist()
        house = self.product('House', artist=artist)
        waiting = self.product('Waiting', artist=artist, source='artist')
        slot = self.active_slot(artist)
        live = self.product('Live', artist=artist, source='artist', slot=slot)
        rejected = self.product('Rejected', artist=artist, status='rejected')
        from artapp.models import Artproducts
        titles = set(Artproducts.objects.public().values_list('title', flat=True))
        self.assertEqual(titles, {'House', 'Live'})
        slot.end_date = timezone.now() - timedelta(minutes=1)  # expired by date, even if status still says active
        slot.save()
        self.assertEqual(set(Artproducts.objects.public().values_list('title', flat=True)), {'House'})
