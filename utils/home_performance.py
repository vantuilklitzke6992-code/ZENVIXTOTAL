import logging
from typing import Literal, TypedDict, cast

from flask import g, has_request_context


_home_performance_logger = logging.getLogger("zenvix.home_performance")


class HomePerformanceMetrics(TypedDict):
    request_started: float
    sql_queries: int
    sql_ms: float
    auth_sql_ms: float
    provider_sql_ms: float
    presence_cleanup_ms: float
    authenticated: bool
    providers_processed: int
    python_ms: float
    selection_ms: float
    template_ms: float
    route_ms: float
    request_ms: float


def create_home_performance_metrics(
    request_started: float,
) -> HomePerformanceMetrics:
    return HomePerformanceMetrics(
        request_started=request_started,
        sql_queries=0,
        sql_ms=0.0,
        auth_sql_ms=0.0,
        provider_sql_ms=0.0,
        presence_cleanup_ms=0.0,
        authenticated=False,
        providers_processed=0,
        python_ms=0.0,
        selection_ms=0.0,
        template_ms=0.0,
        route_ms=0.0,
        request_ms=0.0,
    )


def get_home_performance_metrics() -> HomePerformanceMetrics | None:
    if not has_request_context():
        return None
    return cast(
        HomePerformanceMetrics | None,
        getattr(g, "home_perf", None),
    )


def record_home_query(
    metrics: HomePerformanceMetrics,
    metric: Literal["auth_sql_ms", "provider_sql_ms", "presence_cleanup_ms"],
    elapsed_ms: float,
) -> None:
    metrics["sql_queries"] += 1
    metrics["sql_ms"] += elapsed_ms
    metrics[metric] += elapsed_ms


def log_home_performance(metrics: HomePerformanceMetrics) -> None:
    if not _home_performance_logger.handlers:
        _home_performance_logger.addHandler(logging.StreamHandler())
    _home_performance_logger.setLevel(logging.INFO)
    _home_performance_logger.propagate = False
    _home_performance_logger.info(
        "home_perf auth=%s sql_queries=%d sql_ms=%.3f "
        "auth_sql_ms=%.3f provider_sql_ms=%.3f "
        "presence_cleanup_ms=%.3f python_ms=%.3f "
        "selection_ms=%.3f template_ms=%.3f route_ms=%.3f "
        "request_ms=%.3f providers=%d",
        "authenticated" if metrics["authenticated"] else "anonymous",
        metrics["sql_queries"],
        metrics["sql_ms"],
        metrics["auth_sql_ms"],
        metrics["provider_sql_ms"],
        metrics["presence_cleanup_ms"],
        metrics["python_ms"],
        metrics["selection_ms"],
        metrics["template_ms"],
        metrics["route_ms"],
        metrics["request_ms"],
        metrics["providers_processed"],
    )
