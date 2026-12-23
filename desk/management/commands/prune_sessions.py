"""Delete expired sessions, encrypted grants, throttles and abandoned previews."""
from datetime import timedelta

from django.contrib.sessions.models import Session
from django.core.management.base import BaseCommand
from django.utils import timezone

from desk.models import Counter, Grant, Order


class Command(BaseCommand):
    help = "Purge expired sessions and reviews without deleting submission records"

    def handle(self, *args, **options):
        now = timezone.now()
        Grant.objects.filter(expires__lte=now).delete()
        Session.objects.filter(expire_date__lte=now).delete()
        Counter.objects.filter(expires__lte=now).delete()
        Order.objects.filter(state="review", created__lt=now-timedelta(minutes=10)).delete()
        self.stdout.write("Expired records removed.")
