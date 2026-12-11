from django.core.management.base import BaseCommand

from artapp.sales import housekeeping


class Command(BaseCommand):
    help = ('Release expired art reservations, remind buyers who have not confirmed a sale, and e-mail '
            'artists whose commission is overdue. Safe to run repeatedly (run it once a day).')

    def handle(self, *args, **options):
        result = housekeeping()
        self.stdout.write(self.style.SUCCESS(
            f"Released {result['released']} reservation(s), sent {result['buyer_reminders']} buyer reminder(s) "
            f"and {result['overdue_notices']} overdue-commission notice(s)."))
