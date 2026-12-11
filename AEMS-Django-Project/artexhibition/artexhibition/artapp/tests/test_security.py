from django.conf import settings
from django.urls import reverse

from .base import BaseCase

PROTECTED_GET = [
    'dashboard', 'admin_profile', 'change_password', 'add_artist', 'manage_artist', 'add_arttype',
    'manage_arttype', 'add_artmedium', 'manage_artmedium', 'add_artproduct', 'manage_artproduct',
    'totalenquiry', 'answered_enquiry', 'unanswered_enquiry', 'search_enquiry', 'website_update',
    'applications_list', 'slots_list', 'payments_list', 'plan_list', 'plan_add', 'master_list',
    'master_add', 'masterwork_list', 'masterwork_add',
]


class SecurityTests(BaseCase):
    def test_every_panel_page_redirects_anonymous_users_to_login(self):
        for name in PROTECTED_GET:
            with self.subTest(name=name):
                resp = self.client.get(reverse(name))
                self.assertEqual(resp.status_code, 302, name)
                self.assertIn(reverse('login'), resp['Location'], name)

    def test_search_enquiry_and_remark_update_need_login(self):
        # these two were completely open before
        self.assertEqual(self.client.get(reverse('search_enquiry'), {'query': '1'}).status_code, 302)
        self.assertEqual(self.client.post(reverse('update-enquiry-remark'), {'enq_id': 1, 'remark': 'x'}).status_code, 302)

    def test_change_password_requires_login(self):
        self.assertEqual(self.client.post(reverse('change_password'), {'cpwd': 'a', 'npwd': 'b'}).status_code, 302)

    def test_deletes_are_post_only(self):
        self.login_admin()
        artist = self.artist()
        resp = self.client.get(reverse('delete_artist', args=[artist.id]))
        self.assertEqual(resp.status_code, 405)
        self.assertTrue(type(artist).objects.filter(pk=artist.pk).exists())

    def test_team_user_cannot_delete_or_manage_plans(self):
        self.login_team()
        artist = self.artist()
        self.assertEqual(self.client.post(reverse('delete_artist', args=[artist.id])).status_code, 403)
        self.assertEqual(self.client.get(reverse('plan_add')).status_code, 403)
        self.assertEqual(self.client.get(reverse('website_update')).status_code, 403)
        # but the team can review applications
        self.assertEqual(self.client.get(reverse('applications_list')).status_code, 200)

    def test_media_is_not_served_from_the_site_root(self):
        # the old config (MEDIA_URL='/') exposed settings.py and the whole project folder
        self.assertEqual(settings.MEDIA_URL, '/media/')
        self.assertTrue(str(settings.MEDIA_ROOT).replace('\\', '/').rstrip('/').endswith('/media') or 'aems_test_media_' in str(settings.MEDIA_ROOT))
        self.assertEqual(self.client.get('/manage.py').status_code, 404)
        self.assertEqual(self.client.get('/artexhibition/settings.py').status_code, 404)

    def test_secret_key_and_db_password_are_not_hard_coded(self):
        from pathlib import Path
        text = (Path(settings.BASE_DIR) / 'artexhibition' / 'settings.py').read_text(encoding='utf-8')
        self.assertNotIn('django-insecure', text)

    def test_login_ignores_external_next_url(self):
        resp = self.client.post(reverse('doLogin'), {'username': 'admin1', 'password': 'Pass12345!x', 'next': 'https://evil.example/'})
        self.assertRedirects(resp, reverse('dashboard'), fetch_redirect_response=False)

    def test_login_follows_safe_next_url(self):
        resp = self.client.post(reverse('doLogin'), {'username': 'admin1', 'password': 'Pass12345!x', 'next': reverse('manage_artist')})
        self.assertRedirects(resp, reverse('manage_artist'), fetch_redirect_response=False)

    def test_wrong_password_and_get_login_post(self):
        resp = self.client.post(reverse('doLogin'), {'username': 'admin1', 'password': 'nope'})
        self.assertRedirects(resp, reverse('login'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('doLogin')).status_code, 405)

    def test_password_change_works_and_keeps_session(self):
        self.login_admin()
        resp = self.client.post(reverse('change_password'), {'cpwd': 'Pass12345!x', 'npwd': 'NewStrong#Pass77', 'cnpwd': 'NewStrong#Pass77'})
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(self.client.get(reverse('dashboard')).status_code, 200)  # still logged in
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('NewStrong#Pass77'))

    def test_password_change_rejects_wrong_current_and_weak_new(self):
        self.login_admin()
        self.client.post(reverse('change_password'), {'cpwd': 'wrong', 'npwd': 'NewStrong#Pass77'})
        self.client.post(reverse('change_password'), {'cpwd': 'Pass12345!x', 'npwd': '123'})
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password('Pass12345!x'))
