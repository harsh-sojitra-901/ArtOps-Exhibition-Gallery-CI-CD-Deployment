from django.core.management.base import BaseCommand

from artapp.services import expire_due_slots


class Command(BaseCommand):
    help = 'Mark finished slots as expired and e-mail artists whose slot ends soon. Run once a day (cron / Task Scheduler).'

    def handle(self, *args, **options):
        expired, reminded = expire_due_slots()
        self.stdout.write(self.style.SUCCESS(f'{expired} slot(s) expired, {reminded} reminder(s) sent.'))
