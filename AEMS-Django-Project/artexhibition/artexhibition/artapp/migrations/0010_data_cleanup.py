from django.db import migrations
from django.utils import timezone


def forwards(apps, schema_editor):
    Artist = apps.get_model('artapp', 'Artist')
    Artproducts = apps.get_model('artapp', 'Artproducts')
    # artists already in the system were added by the team, so treat them as verified
    Artist.objects.filter(is_verified=False).update(is_verified=True, verified_at=timezone.now())
    # fix the old "Potrait" typo so the stored value matches the new choices
    Artproducts.objects.filter(orientation='Potrait').update(orientation='Portrait')


def backwards(apps, schema_editor):
    pass


class Migration(migrations.Migration):
    dependencies = [('artapp', '0009_artistslot_masterartist_slotplan_and_more')]
    operations = [migrations.RunPython(forwards, backwards)]
