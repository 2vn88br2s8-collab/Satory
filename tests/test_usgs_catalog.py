from pathlib import Path

SEED = Path(__file__).parents[1] / "database" / "seeds" / "initial_sources.sql"


def test_usgs_global_earthquake_feeds_are_registered_and_enabled() -> None:
    sql = SEED.read_text(encoding="utf-8")
    expected = {
        "00000000-0000-4000-8000-000000000205": (
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_hour.geojson",
            "interval '60 seconds'",
        ),
        "00000000-0000-4000-8000-000000000209": (
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/significant_day.geojson",
            "interval '5 minutes'",
        ),
        "00000000-0000-4000-8000-000000000210": (
            "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson",
            "interval '5 minutes'",
        ),
    }

    assert "'USGS Earthquake Feeds — Global'" in sql
    assert "'natural_hazard', 'active', NULL, 'en'" in sql
    assert '{"scope":"global"}' in sql
    for endpoint_id, (url, interval) in expected.items():
        block_start = sql.index(f"'{endpoint_id}'")
        block_end = sql.index("\n),", block_start)
        endpoint_block = sql[block_start:block_end]
        assert url in endpoint_block
        assert interval in endpoint_block
        assert "'rest', 'geojson'" in endpoint_block
        assert "true" in endpoint_block

    assert "'https://earthquake.usgs.gov/earthquakes/feed/policy.php'" in sql
    assert "'not_applicable', now(), now()" in sql
    assert '"allow_raw_feed_storage":true' in sql
    assert '"allow_full_text_storage":false' in sql


def test_nws_active_alert_geojson_endpoint_is_registered():
    sql = SEED.read_text(encoding="utf-8")
    endpoint_id = "00000000-0000-4000-8000-000000000211"
    block_start = sql.index(f"'{endpoint_id}'")
    block_end = sql.index("\\n),", block_start)
    endpoint_block = sql[block_start:block_end]

    assert "'US National Weather Service — Active Alerts'" in sql
    assert "https://api.weather.gov/alerts/active" in endpoint_block
    assert "'rest', 'geojson'" in endpoint_block
    assert "interval '60 seconds'" in endpoint_block
    assert "true" in endpoint_block
    assert "https://www.weather.gov/documentation/services-web-alerts" in sql
