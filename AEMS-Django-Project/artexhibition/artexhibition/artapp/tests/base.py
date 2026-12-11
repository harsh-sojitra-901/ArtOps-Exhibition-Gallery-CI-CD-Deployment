import io
import shutil
import tempfile
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from artapp.models import (Artist, ArtistSlot, Artmedium, Artproducts, Arttype, CustomUser, SlotPlan)

TEMP_MEDIA = tempfile.mkdtemp(prefix='aems_test_media_')


def make_image(name='pic.jpg', size=(40, 30), fmt='JPEG', color=(200, 80, 40)):
    buf = io.BytesIO()
    Image.new('RGB', size, color).save(buf, fmt)
    return SimpleUploadedFile(name, buf.getvalue(), content_type=f'image/{fmt.lower()}')


@override_settings(MEDIA_ROOT=TEMP_MEDIA)
class BaseCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEMP_MEDIA, ignore_errors=True)

    def setUp(self):
        cache.clear()
        self.admin = CustomUser.objects.create_user('admin1', 'a@example.com', 'Pass12345!x', user_type='1')
        self.team = CustomUser.objects.create_user('team1', 't@example.com', 'Pass12345!x', user_type='2')

    # ---- helpers
    def login_admin(self):
        self.client.force_login(self.admin)

    def login_team(self):
        self.client.force_login(self.team)

    def artist(self, name='Ria Shah', email='ria@example.com', mobnum='9876543210', verified=True):
        return Artist.objects.create(name=name, email=email, mobnum=mobnum, is_verified=verified)

    def product(self, title='Quiet Harbour', artist=None, source='house', status='approved', slot=None, price='240.00', **kw):
        return Artproducts.objects.create(
            title=title, images=make_image(), dimension='24x30 in', orientation='Landscape', size='Medium',
            artist=artist, sellingprice=Decimal(price), description='A calm study of light and water.',
            source=source, status=status, slot=slot, **kw)

    def plan(self, name='Standard', days=15, price='900', max_artworks=3):
        return SlotPlan.objects.create(name=name, days=days, price=Decimal(price), max_artworks=max_artworks)

    def active_slot(self, artist, days=10, **kw):
        plan = kw.pop('plan', None) or self.plan(name=f'P{SlotPlan.objects.count()}', days=days)
        now = timezone.now()
        return ArtistSlot.objects.create(
            artist=artist, plan=plan, days=days, amount=plan.price, max_artworks=plan.max_artworks,
            status=ArtistSlot.ACTIVE, start_date=now - timedelta(days=1), end_date=now + timedelta(days=days), **kw)
