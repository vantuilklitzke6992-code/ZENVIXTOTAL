from time import perf_counter

from flask import Blueprint, render_template
from services.provider_service import get_providers, enrich_provider
from utils.home_performance import (
    get_home_performance_metrics,
    log_home_performance,
)

public_bp = Blueprint('public', __name__)


@public_bp.route('/', endpoint='home')
def home():
    metrics = get_home_performance_metrics()
    route_started = perf_counter() if metrics is not None else None
    if metrics is None:
        provider_rows = get_providers()
    else:
        provider_rows = get_providers(perf_metrics=metrics)

    processing_started = (
        perf_counter() if metrics is not None else None
    )
    providers = [enrich_provider(provider) for provider in provider_rows]
    if metrics is not None and processing_started is not None:
        metrics["providers_processed"] = len(providers)
        metrics["python_ms"] = (perf_counter() - processing_started) * 1000

    selection_started = perf_counter() if metrics is not None else None
    featured_providers = sorted(
        (
            provider
            for provider in providers
            if provider["rating_count"] > 0
            or provider["completed_services"] > 0
        ),
        key=lambda provider: provider["recommendation_score"],
        reverse=True,
    )[:3]

    online_providers = [
        provider for provider in providers if provider["online"]
    ][:4]

    if metrics is not None and selection_started is not None:
        metrics["selection_ms"] = (
            perf_counter() - selection_started
        ) * 1000

    template_started = perf_counter() if metrics is not None else None
    response = render_template(
        'public/home.html',
        featured_providers=featured_providers,
        online_providers=online_providers,
    )
    if (
        metrics is not None
        and template_started is not None
        and route_started is not None
    ):
        metrics["template_ms"] = (
            perf_counter() - template_started
        ) * 1000
        metrics["route_ms"] = (
            perf_counter() - route_started
        ) * 1000
        metrics["request_ms"] = (
            perf_counter() - metrics["request_started"]
        ) * 1000
        log_home_performance(metrics)
    return response
