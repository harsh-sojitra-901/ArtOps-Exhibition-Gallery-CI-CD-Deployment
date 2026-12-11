"""
One-time helper for projects created with the OLD settings (no MEDIA_ROOT).

The old project stored uploads relative to the folder you started the server from and served the
whole project folder from "/". Uploads now live in <project>/media/ and are served from /media/.
This command rewrites old database paths and moves the files into place. Safe to run repeatedly.

    python manage.py normalize_media --dry-run
    python manage.py normalize_media
"""
import shutil
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand
from django.db.models import ImageField


class Command(BaseCommand):
    help = 'Move old upload paths into MEDIA_ROOT and fix the database references.'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Only show what would change.')

    def handle(self, *args, **options):
        dry = options['dry_run']
        media_root = Path(settings.MEDIA_ROOT)
        base = Path(settings.BASE_DIR)
        changed = moved = missing = 0

        for model in apps.get_app_config('artapp').get_models():
            fields = [f for f in model._meta.get_fields() if isinstance(f, ImageField)]
            for obj in model.objects.all():
                for field in fields:
                    old = getattr(obj, field.name).name
                    if not old:
                        continue
                    new = old[len('media/'):] if old.startswith('media/') else old
                    target = media_root / new
                    if not target.exists():
                        for candidate in (base / old, base / 'media' / old, base / new):
                            if candidate.exists() and candidate != target:
                                self.stdout.write(f'move {candidate} -> {target}')
                                if not dry:
                                    target.parent.mkdir(parents=True, exist_ok=True)
                                    shutil.copy2(candidate, target)
                                moved += 1
                                break
                        else:
                            missing += 1
                            self.stdout.write(self.style.WARNING(f'file not found for {model.__name__} #{obj.pk} {field.name}: {old}'))
                    if new != old:
                        self.stdout.write(f'db   {model.__name__} #{obj.pk} {field.name}: {old} -> {new}')
                        if not dry:
                            model.objects.filter(pk=obj.pk).update(**{field.name: new})
                        changed += 1
        verb = 'Would change' if dry else 'Changed'
        self.stdout.write(self.style.SUCCESS(f'{verb} {changed} database path(s), copied {moved} file(s); {missing} file(s) missing.'))
