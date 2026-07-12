from django.core.management.base import BaseCommand

from sync_consumer.scheduling import register_sync_schedules


class Command(BaseCommand):
    help = 'Register (or update) the HRM-sync scheduled pull tasks in celery beat.'

    def handle(self, *args, **options):
        names = register_sync_schedules()
        self.stdout.write(self.style.SUCCESS(
            f"Registered {len(names)} sync schedule(s): {', '.join(names)}"))
        self.stdout.write(
            "Ensure `celery -A nexora_erp beat` is running for these to fire.")
