from django.urls import reverse

from artapp.models import Artist, Artmedium, Artproducts, Arttype

from .base import BaseCase, make_image


class AdminCrudTests(BaseCase):
    def setUp(self):
        super().setUp()
        self.login_admin()

    # ---- art type / medium
    def test_add_type_and_medium_with_duplicate_check(self):
        self.client.post(reverse('add_arttype'), {'arttype': 'Oil'})
        self.client.post(reverse('add_arttype'), {'arttype': 'oil'})  # duplicate, different case
        self.client.post(reverse('add_arttype'), {'arttype': '   '})  # blank
        self.assertEqual(Arttype.objects.count(), 1)
        self.client.post(reverse('add_artmedium'), {'artmedium': 'Canvas'})
        self.client.post(reverse('add_artmedium'), {'artmedium': 'CANVAS'})
        self.assertEqual(Artmedium.objects.count(), 1)

    def test_delete_type_and_medium(self):
        t = Arttype.objects.create(arttype='Oil')
        m = Artmedium.objects.create(artmedium='Canvas')
        self.assertEqual(self.client.post(reverse('delete_arttype', args=[t.id])).status_code, 302)
        self.assertEqual(self.client.post(reverse('delete_artmedium', args=[m.id])).status_code, 302)
        self.assertEqual(Arttype.objects.count() + Artmedium.objects.count(), 0)

    def test_deleting_a_type_keeps_its_artworks(self):
        t = Arttype.objects.create(arttype='Oil')
        p = self.product(arttype=t)
        self.client.post(reverse('delete_arttype', args=[t.id]))
        p.refresh_from_db()
        self.assertIsNone(p.arttype)

    # ---- artist
    def artist_payload(self, **kw):
        data = {'name': 'Ria Shah', 'mobnum': '9876543210', 'email': 'Ria@Example.com',
                'edudetails': 'BFA', 'awarddetails': 'None', 'images': make_image()}
        data.update(kw)
        return data

    def test_add_edit_delete_artist(self):
        resp = self.client.post(reverse('add_artist'), self.artist_payload())
        self.assertEqual(resp.status_code, 302)
        artist = Artist.objects.get()
        self.assertEqual(artist.email, 'ria@example.com')  # normalised
        resp = self.client.post(reverse('edit_artist'), {'artist_id': artist.id, 'name': 'Ria S.', 'mobnum': '9876543210',
                                                         'email': 'ria@example.com', 'edudetails': 'BFA', 'awarddetails': 'x'})
        self.assertRedirects(resp, reverse('manage_artist'))
        artist.refresh_from_db()
        self.assertEqual(artist.name, 'Ria S.')
        self.assertTrue(artist.images)  # old image kept when no new one is uploaded
        self.client.post(reverse('delete_artist', args=[artist.id]))
        self.assertEqual(Artist.objects.count(), 0)

    def test_artist_validation_and_duplicates(self):
        self.client.post(reverse('add_artist'), self.artist_payload())
        for bad in ({'email': 'Ria@example.com'}, {'mobnum': '9876543210'}, {'mobnum': '12ab'}, {'email': 'nope'}):
            self.client.post(reverse('add_artist'), self.artist_payload(**{'name': 'Other', **bad}))
        self.assertEqual(Artist.objects.count(), 1)

    def test_artist_without_photo_does_not_break_pages(self):
        a = self.artist()
        self.assertEqual(self.client.get(reverse('view_artist', args=[a.id])).status_code, 200)
        self.assertEqual(self.client.get(reverse('manage_artist')).status_code, 200)
        self.product(artist=a)
        self.client.logout()
        p = Artproducts.objects.get()
        self.assertEqual(self.client.get(reverse('view_singleproduct', args=[p.id])).status_code, 200)

    def test_editing_missing_artist_is_404_not_500(self):
        self.assertEqual(self.client.post(reverse('edit_artist'), {'artist_id': 999}).status_code, 404)
        self.assertEqual(self.client.get(reverse('view_artist', args=[999])).status_code, 404)

    def test_artist_with_artworks_cannot_be_deleted_by_accident(self):
        a = self.artist()
        self.product(artist=a)
        self.client.post(reverse('delete_artist', args=[a.id]))
        self.assertTrue(Artist.objects.filter(pk=a.pk).exists())
        self.assertEqual(Artproducts.objects.count(), 1)

    # ---- products
    def product_payload(self, **kw):
        data = {'title': 'Sunrise', 'images': make_image(), 'dimension': '10x12 in', 'orientation': 'Portrait',
                'size': 'Small', 'sellingprice': '150.50', 'description': 'Warm light.', 'source': 'house'}
        data.update(kw)
        return data

    def test_add_product_needs_only_the_main_image(self):
        resp = self.client.post(reverse('add_artproduct'), self.product_payload())
        self.assertRedirects(resp, reverse('add_artproduct'))
        p = Artproducts.objects.get()
        self.assertEqual(str(p.sellingprice), '150.50')
        self.assertFalse(p.image1)

    def test_add_product_validation(self):
        bad_cases = [
            {'sellingprice': '-5'}, {'sellingprice': 'abc'}, {'orientation': 'Diagonal'}, {'title': ''},
            {'source': 'artist'},  # slot listing without an artist
        ]
        for bad in bad_cases:
            with self.subTest(bad=bad):
                self.client.post(reverse('add_artproduct'), self.product_payload(**bad))
        self.assertEqual(Artproducts.objects.count(), 0)

    def test_non_image_upload_is_rejected(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        fake = SimpleUploadedFile('x.jpg', b'this is not an image', content_type='image/jpeg')
        self.client.post(reverse('add_artproduct'), self.product_payload(images=fake))
        self.assertEqual(Artproducts.objects.count(), 0)

    def test_edit_product_including_one_without_an_artist(self):
        p = self.product()  # no artist: the old edit page posted the text "None" here
        resp = self.client.get(reverse('view_artproduct', args=[p.id]))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'value="None"')
        resp = self.client.post(reverse('edit_artproduct'), {
            'pro_id': p.id, 'title': 'Renamed', 'dimension': '1x1', 'orientation': 'Square', 'size': 'Large',
            'sellingprice': '99', 'description': 'new', 'source': 'house', 'artist': '', 'arttype': '', 'artmedium': ''})
        self.assertRedirects(resp, reverse('manage_artproduct'))
        p.refresh_from_db()
        self.assertEqual(p.title, 'Renamed')
        self.assertTrue(p.images)

    def test_delete_product_and_manage_page(self):
        p = self.product()
        self.assertEqual(self.client.get(reverse('manage_artproduct')).status_code, 200)
        self.client.post(reverse('delete_artproduct', args=[p.id]))
        self.assertEqual(Artproducts.objects.count(), 0)
        self.assertEqual(self.client.post(reverse('delete_artproduct', args=[p.id])).status_code, 404)

    def test_pagination_survives_bad_page_numbers(self):
        for i in range(12):
            self.product(title=f'P{i}')
        for page in ('1', '2', '99', 'abc', '-1', ''):
            self.assertEqual(self.client.get(reverse('manage_artproduct'), {'page': page}).status_code, 200)

    # ---- misc admin pages
    def test_all_panel_pages_render_with_data(self):
        a = self.artist()
        p = self.product(artist=a)
        for url in [reverse(n) for n in ['dashboard', 'admin_profile', 'change_password', 'add_artist', 'manage_artist',
                                         'add_arttype', 'manage_arttype', 'add_artmedium', 'manage_artmedium',
                                         'add_artproduct', 'manage_artproduct', 'totalenquiry', 'answered_enquiry',
                                         'unanswered_enquiry', 'search_enquiry', 'website_update', 'applications_list',
                                         'slots_list', 'payments_list', 'plan_list', 'plan_add', 'master_list', 'master_add',
                                         'masterwork_list', 'masterwork_add']]:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_profile_update(self):
        resp = self.client.post(reverse('admin_profile_update'), {'first_name': 'Neha', 'last_name': 'K', 'email': 'neha@example.com'})
        self.assertEqual(resp.status_code, 302)
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.first_name, 'Neha')
        self.client.post(reverse('admin_profile_update'), {'first_name': 'X', 'last_name': 'Y', 'email': 'bad'})
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.first_name, 'Neha')

    def test_website_page_update(self):
        self.client.get(reverse('website_update'))
        from artapp.models import Page
        page = Page.objects.first()
        self.assertIsNotNone(page)
        self.client.post(reverse('website_update'), {'web_id': page.id, 'pagetitle': 'AEMS', 'address': 'Ahmedabad',
                                                      'aboutus': 'Hello', 'email': 'x@y.com', 'mobilenumber': '+91 98765 43210'})
        page.refresh_from_db()
        self.assertEqual(page.mobilenumber, '+91 98765 43210')  # used to be an integer field that dropped '+' and zeros

    def test_sidebar_shows_avatar_even_without_profile_picture(self):
        self.assertContains(self.client.get(reverse('dashboard')), 'avatar.svg')
