from django.db import models


class BrokerApp(models.Model):
    sealed = models.TextField()
    revision = models.CharField(max_length=64)


class Grant(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    owner = models.CharField(max_length=64, db_index=True)
    sealed = models.TextField()
    expires = models.DateTimeField(db_index=True)
    revision = models.CharField(max_length=64)
    armed_until = models.DateTimeField(null=True)


class Counter(models.Model):
    key = models.CharField(max_length=128, primary_key=True)
    count = models.IntegerField(default=0)
    expires = models.DateTimeField(db_index=True)


class Order(models.Model):
    key = models.CharField(max_length=64, primary_key=True)
    owner = models.CharField(max_length=64, db_index=True)
    session = models.CharField(max_length=64)
    created = models.DateTimeField(auto_now_add=True)
    sent = models.DateTimeField(null=True)
    body = models.JSONField()
    tag = models.CharField(max_length=24, unique=True)
    broker_id = models.CharField(max_length=80, blank=True)
    state = models.CharField(max_length=24, default="review")


class IndexCall(models.Model):
    """Immutable decision, followed by at most one observed outcome."""

    owner = models.CharField(max_length=64)
    symbol = models.CharField(max_length=32)
    minute = models.BigIntegerField()
    issued = models.BigIntegerField()
    tick = models.BigIntegerField()
    target = models.BigIntegerField()
    entry = models.FloatField()
    forecast = models.FloatField()
    side = models.SmallIntegerField()
    regime = models.CharField(max_length=24)
    model = models.CharField(max_length=24)
    close = models.FloatField(null=True)

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner", "symbol", "minute"], name="one_index_call_per_minute"
            ),
        )
        indexes = (models.Index(fields=["owner", "target"]),)


class ExecutionDay(models.Model):
    """Minimized, encrypted FYERS trade book for an account and IST date."""

    owner = models.CharField(max_length=64)
    day = models.DateField()
    sealed = models.TextField()
    fetched = models.BigIntegerField()

    class Meta:
        constraints = (
            models.UniqueConstraint(
                fields=["owner", "day"], name="one_trade_book_per_day"
            ),
        )
