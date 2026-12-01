from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from service.models import PublicEmailVerification


class Command(BaseCommand):
    help = 'Usuwa stare rekordy weryfikacji publicznych adresów e-mail.'

    def handle(self, *args, **options):
        cutoff = timezone.now() - timedelta(hours=1)
        deleted_count, _ = PublicEmailVerification.objects.filter(
            created_at__lt=cutoff,
        ).delete()

        self.stdout.write(f'Usunięto rekordów: {deleted_count}')
