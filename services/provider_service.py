import threading
import time

from utils.db import get_db
from utils.home_performance import HomePerformanceMetrics, record_home_query


_presence_cleanup_lock = threading.Lock()
_last_presence_cleanup = 0.0


def get_providers(
    search=None,
    category=None,
    city=None,
    online_only=False,
    perf_metrics: HomePerformanceMetrics | None = None,
):
    global _last_presence_cleanup

    db = get_db()
    now = time.monotonic()
    if now - _last_presence_cleanup >= 60:
        with _presence_cleanup_lock:
            now = time.monotonic()
            if now - _last_presence_cleanup >= 60:
                cleanup_started = (
                    time.perf_counter() if perf_metrics is not None else None
                )
                db.execute(
                    "UPDATE usuarios SET status_online = 'offline' "
                    "WHERE status_online = 'online' "
                    "AND ultimo_acesso < datetime('now', '-5 minutes')"
                )
                db.commit()
                if cleanup_started is not None and perf_metrics is not None:
                    record_home_query(
                        perf_metrics,
                        "presence_cleanup_ms",
                        (time.perf_counter() - cleanup_started) * 1000,
                    )
                _last_presence_cleanup = now

    query = """
        SELECT u.*,
               CASE WHEN u.status_online = 'online'
                          AND u.ultimo_acesso >= datetime('now', '-5 minutes')
                    THEN 1 ELSE 0 END AS online,
               ratings.avg_rating AS rating,
               COALESCE(ratings.rating_count, 0) AS rating_count,
               COALESCE(completed.completed_services, 0) AS completed_services,
               COALESCE(
                   availability.availability_count, 0
               ) AS availability_count
        FROM usuarios u
        LEFT JOIN (
            SELECT profissional_id, AVG(nota) AS avg_rating,
                   COUNT(*) AS rating_count
            FROM avaliacoes
            GROUP BY profissional_id
        ) ratings ON ratings.profissional_id = u.id
        LEFT JOIN (
            SELECT profissional_id, COUNT(*) AS completed_services
            FROM servicos
            WHERE status = 'Concluído'
            GROUP BY profissional_id
        ) completed ON completed.profissional_id = u.id
        LEFT JOIN (
            SELECT profissional_id, COUNT(*) AS availability_count
            FROM disponibilidade
            GROUP BY profissional_id
        ) availability ON availability.profissional_id = u.id
        WHERE u.tipo IN ('profissional', 'empresa')
          AND u.approval_status = 'Ativo'
    """
    filters = []
    params = []

    if search:
        like_value = f"%{search}%"
        filters.append(
            "(u.nome LIKE ? OR u.especialidade LIKE ? "
            "OR u.empresa_nome LIKE ? OR u.bio LIKE ? OR u.cidade LIKE ?)"
        )
        params.extend([like_value] * 5)

    if category:
        filters.append("u.especialidade LIKE ?")
        params.append(f"%{category}%")

    if city:
        filters.append("u.cidade LIKE ?")
        params.append(f"%{city}%")

    if online_only:
        filters.append(
            "u.status_online = 'online' "
            "AND u.ultimo_acesso >= datetime('now', '-5 minutes')"
        )

    if filters:
        query += " AND " + " AND ".join(filters)

    query_started = (
        time.perf_counter() if perf_metrics is not None else None
    )
    providers = db.execute(query, tuple(params)).fetchall()
    if query_started is not None and perf_metrics is not None:
        record_home_query(
            perf_metrics,
            "provider_sql_ms",
            (time.perf_counter() - query_started) * 1000,
        )
    return providers


def get_provider_rating(provider_id):
    db = get_db()
    row = db.execute(
        "SELECT AVG(nota) AS avg_rating, COUNT(*) AS total FROM avaliacoes WHERE profissional_id = ?",
        (provider_id,),
    ).fetchone()
    avg_rating = row["avg_rating"]
    return (round(avg_rating, 1), row["total"]) if avg_rating is not None else (None, row["total"])


def get_availability_for_user(user_id):
    db = get_db()
    return db.execute(
        "SELECT * FROM disponibilidade WHERE profissional_id = ? ORDER BY id DESC",
        (user_id,),
    ).fetchall()


def get_online_providers(limit=None):
    providers = [enrich_provider(provider) for provider in get_providers(online_only=True)]
    return providers[:limit] if limit else providers


def get_favorite_providers(client_id):
    db = get_db()
    rows = db.execute(
        """
        SELECT u.*, AVG(a.nota) AS rating, COUNT(a.id) AS rating_count
        FROM favoritos f
        JOIN usuarios u ON f.profissional_id = u.id
        LEFT JOIN avaliacoes a ON u.id = a.profissional_id
        WHERE f.cliente_id = ?
        GROUP BY u.id
        """,
        (client_id,),
    ).fetchall()
    return rows


def get_user_review_count(user_id):
    db = get_db()
    row = db.execute("SELECT COUNT(*) AS total FROM avaliacoes WHERE cliente_id = ?", (user_id,)).fetchone()
    return row["total"] if row else 0


def get_service_by_id(service_id):
    db = get_db()
    return db.execute(
        """
        SELECT s.*, c.nome AS cliente_nome, p.nome AS profissional_nome, p.tipo AS profissional_tipo, c.cidade AS cliente_cidade
        FROM servicos s
        LEFT JOIN usuarios c ON s.cliente_id = c.id
        LEFT JOIN usuarios p ON s.profissional_id = p.id
        WHERE s.id = ?
        """,
        (service_id,),
    ).fetchone()


def enrich_provider(provider):
    keys = provider.keys()
    metric_keys = {
        "rating",
        "rating_count",
        "completed_services",
        "availability_count",
    }
    if metric_keys.issubset(keys):
        rating = provider["rating"]
        rating = round(rating, 1) if rating is not None else None
        rating_count = provider["rating_count"]
        completed_services = provider["completed_services"]
        availability_count = provider["availability_count"]
    else:
        rating, rating_count = get_provider_rating(provider["id"])
        db = get_db()
        completed_services = db.execute(
            "SELECT COUNT(*) AS total FROM servicos "
            "WHERE profissional_id = ? AND status = 'Concluído'",
            (provider["id"],),
        ).fetchone()["total"]
        availability_count = len(get_availability_for_user(provider["id"]))

    if "online" in keys:
        online = provider["online"]
    else:
        online = get_db().execute(
            "SELECT CASE WHEN status_online = 'online' "
            "AND ultimo_acesso >= datetime('now', '-5 minutes') "
            "THEN 1 ELSE 0 END AS online FROM usuarios WHERE id = ?",
            (provider["id"],),
        ).fetchone()["online"]

    provider_data = {
        **dict(provider),
        "rating": rating,
        "rating_count": rating_count,
        "completed_services": completed_services,
        "online": bool(online),
        "availability_count": availability_count,
    }
    provider_data["recommendation_score"] = get_provider_recommendation_score(
        provider_data
    )
    return provider_data


def get_provider_recommendation_score(provider, requested_category=None):
    requested_category = (requested_category or "").strip().lower()
    rating = provider.get("rating") or 0.0
    rating_count = provider.get("rating_count") or 0
    availability_count = provider.get("availability_count") or 0
    completed_services = provider.get("completed_services") or 0
    online_bonus = 6 if provider.get("online") else 0
    category_bonus = 0

    if requested_category:
        specialty = (provider.get("especialidade") or "").lower()
        if requested_category in specialty:
            category_bonus = 20

    score = (
        (rating * 10)
        + min(rating_count * 4, 30)
        + min(availability_count * 8, 24)
        + min(completed_services * 0.4, 12)
        + online_bonus
        + category_bonus
    )
    return round(score, 2)
