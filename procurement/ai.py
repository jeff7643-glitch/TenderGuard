import math
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.core.cache import cache
from django.db.models import Count, Max
from django.utils import timezone
from sklearn.ensemble import IsolationForest

from .models import Tender

MIN_COMPARABLE_RECORDS = 5
MIN_COMPARABLE_ENTITIES = 3
MIN_HIGH_PRICE_VARIANCE = Decimal("25")
SIGNAL_CACHE_SECONDS = 300


def _normalized(value):
    return " ".join(value.split()).casefold()


def _find_high_price_outliers(tenders):
    groups = defaultdict(list)
    for tender in tenders:
        if not tender.specification.strip() or tender.unit_price <= 0:
            continue
        key = (
            _normalized(tender.item),
            _normalized(tender.specification),
            _normalized(tender.unit),
            tender.currency.upper(),
        )
        groups[key].append(tender)

    signals = {}
    for comparable in groups.values():
        entities = {_normalized(tender.entity) for tender in comparable}
        if (
            len(comparable) < MIN_COMPARABLE_RECORDS
            or len(entities) < MIN_COMPARABLE_ENTITIES
        ):
            continue

        prices = [tender.unit_price for tender in comparable]
        if len(set(prices)) < 2:
            continue

        model = IsolationForest(n_estimators=100, random_state=42)
        predictions = model.fit_predict(
            [[math.log(float(price))] for price in prices]
        )
        median_price = median(prices)

        for tender, prediction in zip(comparable, predictions):
            variance = (tender.unit_price / median_price - 1) * 100
            if prediction != -1 or variance < MIN_HIGH_PRICE_VARIANCE:
                continue
            signals[tender.pk] = {
                "median_price": f"{median_price:.2f}",
                "variance_pct": float(variance.quantize(Decimal("0.1"))),
                "comparable_records": len(comparable),
                "comparable_entities": len(entities),
            }
    return signals


def public_price_anomalies():
    cutoff = timezone.localdate() - timedelta(days=365)
    recent_public = Tender.objects.filter(
        is_published=True,
        published_on__gte=cutoff,
    )
    version = recent_public.aggregate(
        record_count=Count("pk"),
        latest_update=Max("updated_at"),
    )
    latest_update = version["latest_update"]
    cache_key = "public-price-anomalies-v1:{}:{}:{}".format(
        cutoff.isoformat(),
        version["record_count"],
        latest_update.isoformat() if latest_update else "empty",
    )
    return cache.get_or_set(
        cache_key,
        lambda: _find_high_price_outliers(
            recent_public.only(
                "pk",
                "entity",
                "item",
                "specification",
                "unit",
                "currency",
                "unit_price",
            )
        ),
        timeout=SIGNAL_CACHE_SECONDS,
    )
