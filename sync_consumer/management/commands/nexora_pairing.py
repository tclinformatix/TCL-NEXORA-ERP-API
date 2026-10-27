from django.core.management.base import BaseCommand

from sync_consumer import instance_pairing
from sync_consumer.models import IntegrationIdentity


class Command(BaseCommand):
    help = "Show or reset which HRM database this one is paired with."

    def add_arguments(self, parser):
        parser.add_argument('--reset', action='store_true',
                            help='Forget the paired HRM instance; the next call pairs afresh.')

    def handle(self, *args, **options):
        identity = IntegrationIdentity.current()
        self.stdout.write(f"own instance : {identity.instance_id}")
        self.stdout.write(f"paired with  : {identity.paired_peer_id or '(nobody yet)'}"
                          + (f" since {identity.paired_at:%Y-%m-%d %H:%M}" if identity.paired_at else ''))
        if options['reset']:
            previous = instance_pairing.reset_pairing()
            self.stdout.write(self.style.WARNING(
                f"Pairing with {previous or '(nobody)'} cleared. The next HRM call pairs afresh."))
