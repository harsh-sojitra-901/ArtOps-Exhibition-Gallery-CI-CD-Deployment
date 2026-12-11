import tempfile
from pathlib import Path

from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse

from artapp.models import Artproducts, MasterArtist, MasterArtwork, SlotPlan

from .base import BaseCase, make_image


class MastersTests(BaseCase):
    def test_seed_is_idempotent_and_pages_work_without_images(self):
        call_command('seed_masters')
        count = MasterArtwork.objects.count()
        self.assertGreaterEqual(count, 10)
        call_command('seed_masters')
        self.assertEqual(MasterArtwork.objects.count(), count)
        resp = self.client.get(reverse('masters_list'))
        self.assertContains(resp, 'Starry Night')
        self.assertContains(resp, 'not for sale')
        work = MasterArtwork.objects.first()
        self.assertContains(self.client.get(reverse('master_work', args=[work.id])), 'Not for sale')
        self.assertEqual(self.client.get(reverse('masters_list'), {'artist': MasterArtist.objects.first().id}).status_code, 200)
        self.assertEqual(self.client.get(reverse('masters_list'), {'artist': 'x'}).status_code, 200)

    def test_all_seeded_artists_are_in_the_public_domain(self):
        call_command('seed_masters')
        for m in MasterArtist.objects.all():
            self.assertLess(m.died_year, 1955, m.name)  # died > 70 years before 2026
        self.assertTrue(all(w.source_url.startswith('https://commons.wikimedia.org/') for w in MasterArtwork.objects.all()))

    def test_unpublished_items_are_hidden(self):
        call_command('seed_masters')
        w = MasterArtwork.objects.first()
        w.is_published = False
        w.save()
        self.assertEqual(self.client.get(reverse('master_work', args=[w.id])).status_code, 404)

    def test_masters_crud_in_panel(self):
        self.login_admin()
        self.client.post(reverse('master_add'), {'name': 'Test Master', 'born_year': 1800, 'died_year': 1850, 'is_published': 'on'})
        m = MasterArtist.objects.get()
        self.client.post(reverse('master_add'), {'name': 'Bad Dates', 'born_year': 1900, 'died_year': 1800})
        self.assertEqual(MasterArtist.objects.count(), 1)
        self.client.post(reverse('masterwork_add'), {'master': m.id, 'title': 'Piece', 'image': make_image(), 'is_published': 'on',
                                                     'license_note': 'PD'})
        w = MasterArtwork.objects.get()
        self.assertTrue(w.image)
        self.client.post(reverse('masterwork_edit', args=[w.id]), {'master': m.id, 'title': 'Piece 2', 'license_note': 'PD', 'is_published': 'on'})
        w.refresh_from_db()
        self.assertEqual(w.title, 'Piece 2')
        self.client.post(reverse('master_delete', args=[m.id]))
        self.assertEqual(MasterArtwork.objects.count(), 0)  # works go with the master

    def test_plans_crud(self):
        self.login_admin()
        self.client.post(reverse('plan_add'), {'name': 'Mini', 'days': 7, 'price': '299', 'max_artworks': 2, 'is_active': 'on'})
        self.client.post(reverse('plan_add'), {'name': 'Bad', 'days': 0, 'price': '-1', 'max_artworks': 0})
        self.assertEqual(SlotPlan.objects.count(), 1)
        plan = SlotPlan.objects.get()
        self.assertContains(self.client.get(reverse('apply')), 'Mini')
        self.client.post(reverse('plan_delete', args=[plan.id]))
        self.assertEqual(SlotPlan.objects.count(), 0)

    def test_seed_slot_plans(self):
        call_command('seed_slot_plans')
        call_command('seed_slot_plans')
        self.assertEqual(SlotPlan.objects.count(), 4)


class NormalizeMediaTests(BaseCase):
    def test_old_paths_are_rewritten_and_files_moved(self):
        with tempfile.TemporaryDirectory() as tmp, override_settings(MEDIA_ROOT=tmp, BASE_DIR=Path(tmp) / 'proj'):
            base = Path(tmp) / 'proj'
            (base / 'artpics' / 'images').mkdir(parents=True)
            old_file = base / 'artpics' / 'images' / 'old.jpg'
            old_file.write_bytes(make_image().read())
            p = self.product()
            Artproducts.objects.filter(pk=p.pk).update(images='artpics/images/old.jpg')
            call_command('normalize_media', '--dry-run')
            self.assertFalse((Path(tmp) / 'artpics' / 'images' / 'old.jpg').exists())
            call_command('normalize_media')
            self.assertTrue((Path(tmp) / 'artpics' / 'images' / 'old.jpg').exists())
            # a path that used to start with "media/" is cleaned up
            self.admin.profile_pic = 'media/profile_pic/me.jpg'
            self.admin.save()
            (Path(tmp) / 'profile_pic').mkdir()
            (Path(tmp) / 'profile_pic' / 'me.jpg').write_bytes(b'x')
            call_command('normalize_media')
            self.admin.refresh_from_db()
            self.assertEqual(self.admin.profile_pic.name, 'profile_pic/me.jpg')
