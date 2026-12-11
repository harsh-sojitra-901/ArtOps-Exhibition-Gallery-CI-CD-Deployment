from decimal import Decimal

from django.core.management.base import BaseCommand

from artapp.models import SlotPlan

PLANS = [
    ('Starter', 7, '499', 3, 'A short trial to test the waters'),
    ('Standard', 15, '899', 6, 'Two weeks of exposure'),
    ('Plus', 30, '1499', 10, 'A full month online'),
    ('Season', 90, '3499', 20, 'A whole season - best value per day'),
]


class Command(BaseCommand):
    help = 'Create four example slot plans. The prices are PLACEHOLDERS - edit them in the panel (Slot Plans).'

    def handle(self, *args, **options):
        created = 0
        for name, days, price, max_art, desc in PLANS:
            _, was_created = SlotPlan.objects.get_or_create(
                name=name, defaults={'days': days, 'price': Decimal(price), 'max_artworks': max_art, 'description': desc})
            created += was_created
        self.stdout.write(self.style.SUCCESS(f'{created} plan(s) created. Remember: prices are placeholders.'))
