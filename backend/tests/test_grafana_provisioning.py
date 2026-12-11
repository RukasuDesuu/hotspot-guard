"""Contract tests for Grafana provisioning and docker-compose wiring (WBS 6.2).

YAML provisioning files and Grafana dashboard JSONs are not imported, linted
or type-checked by Python tooling, so a typo in a datasource UID, bucket name,
mount path or Flux ``_field`` filter would silently produce empty panels when
``docker compose up`` runs. These tests bind ``docker-compose.yml``,
``grafana/provisioning/*``, ``grafana/dashboards/*.json`` and ``twin.influx``
to the same schema.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

import pytest
import yaml

from twin.influx import DEFAULT_BUCKET, DEFAULT_ORG, FIELD_NAMES, MEASUREMENT

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
COMPOSE_PATH: Final = REPO_ROOT / "docker-compose.yml"
GRAFANA_DIR: Final = REPO_ROOT / "grafana"
DATASOURCE_FILE: Final = GRAFANA_DIR / "provisioning" / "datasources" / "influxdb.yaml"
DASHBOARDS_PROVIDER_FILE: Final = GRAFANA_DIR / "provisioning" / "dashboards" / "dashboards.yaml"
DASHBOARDS_DIR: Final = GRAFANA_DIR / "dashboards"

EXPECTED_DATASOURCE_UID: Final = "twin-influxdb"
_FIELD_FILTER_RE: Final = re.compile(r'r\._field\s*==\s*"([^"]+)"')
_MEASUREMENT_FILTER_RE: Final = re.compile(r'r\._measurement\s*==\s*"([^"]+)"')
_BUCKET_RE: Final = re.compile(r'bucket:\s*"([^"]+)"')


def _load_yaml(path: Path) -> dict[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), f"{path} must parse as a YAML mapping"
    return raw


def _dashboard_paths() -> list[Path]:
    return sorted(DASHBOARDS_DIR.glob("*.json"))


def test_compose_mounts_provisioning_and_dashboards_and_aligns_env() -> None:
    compose = _load_yaml(COMPOSE_PATH)
    services = compose["services"]
    influx_env = services["influxdb"]["environment"]
    grafana = services["grafana"]
    grafana_env = grafana["environment"]
    grafana_volumes = list(grafana["volumes"])

    assert influx_env["DOCKER_INFLUXDB_INIT_ORG"] == DEFAULT_ORG
    assert influx_env["DOCKER_INFLUXDB_INIT_BUCKET"] == DEFAULT_BUCKET
    assert "INFLUXDB_TOKEN" in str(influx_env["DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"])
    assert grafana_env["INFLUXDB_TOKEN"] == influx_env["DOCKER_INFLUXDB_INIT_ADMIN_TOKEN"]
    assert str(grafana_env["GF_AUTH_ANONYMOUS_ENABLED"]).lower() == "true"

    assert (
        "./grafana/provisioning/datasources:/etc/grafana/provisioning/datasources:ro"
        in grafana_volumes
    )
    assert (
        "./grafana/provisioning/dashboards:/etc/grafana/provisioning/dashboards:ro"
        in grafana_volumes
    )
    assert "./grafana/dashboards:/etc/grafana/dashboards:ro" in grafana_volumes

    home_path = str(grafana_env["GF_DASHBOARDS_DEFAULT_HOME_DASHBOARD_PATH"])
    assert home_path.startswith("/etc/grafana/dashboards/")
    home_file = DASHBOARDS_DIR / Path(home_path).name
    assert home_file.is_file(), f"default home dashboard {home_file} does not exist"


def test_datasource_provisioning_matches_compose_influxdb() -> None:
    cfg = _load_yaml(DATASOURCE_FILE)
    assert cfg["apiVersion"] == 1
    datasources = cfg["datasources"]
    assert len(datasources) == 1
    ds = datasources[0]

    assert ds["uid"] == EXPECTED_DATASOURCE_UID
    assert ds["type"] == "influxdb"
    assert ds["access"] == "proxy"
    assert ds["url"] == "http://influxdb:8086"
    assert ds["isDefault"] is True
    assert ds["jsonData"]["version"] == "Flux"
    assert ds["jsonData"]["organization"] == DEFAULT_ORG
    assert ds["jsonData"]["defaultBucket"] == DEFAULT_BUCKET
    assert ds["secureJsonData"]["token"] == "$__env{INFLUXDB_TOKEN}"


def test_dashboard_provider_points_at_mounted_dashboards_dir() -> None:
    cfg = _load_yaml(DASHBOARDS_PROVIDER_FILE)
    assert cfg["apiVersion"] == 1
    providers = cfg["providers"]
    assert len(providers) == 1
    provider = providers[0]
    assert provider["type"] == "file"
    assert provider["options"]["path"] == "/etc/grafana/dashboards"


def test_dashboards_exist_and_have_unique_uids() -> None:
    paths = _dashboard_paths()
    names = {p.name for p in paths}
    assert {"twin-overview.json", "twin-diagnostics.json"} <= names

    uids: list[str] = []
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert isinstance(data, dict)
        assert data["uid"]
        assert data["title"]
        assert data["schemaVersion"] >= 39
        assert data["editable"] is False
        uids.append(data["uid"])
    assert len(uids) == len(set(uids)), f"duplicate dashboard uids: {uids}"


@pytest.mark.parametrize("dashboard_path", _dashboard_paths(), ids=lambda p: p.name)
def test_dashboard_panels_and_flux_queries_match_influx_schema(dashboard_path: Path) -> None:
    dashboard = json.loads(dashboard_path.read_text(encoding="utf-8"))

    # Template variables must bind to the provisioned InfluxDB datasource and
    # query the canonical bucket and measurement.
    variables = dashboard["templating"]["list"]
    assert any(v["name"] == "session_id" for v in variables)
    for var in variables:
        if var.get("type") == "query":
            assert var["datasource"]["uid"] == EXPECTED_DATASOURCE_UID
            assert var["datasource"]["type"] == "influxdb"
            query = str(var["query"])
            assert _BUCKET_RE.findall(query) == [DEFAULT_BUCKET]
            assert _MEASUREMENT_FILTER_RE.findall(query) == [MEASUREMENT]

    panels = dashboard["panels"]
    assert panels, f"{dashboard_path.name} defines no panels"

    panel_ids: list[int] = []
    for panel in panels:
        panel_ids.append(int(panel["id"]))
        assert panel["datasource"]["uid"] == EXPECTED_DATASOURCE_UID
        assert panel["datasource"]["type"] == "influxdb"
        assert panel["targets"], f"panel {panel['title']!r} has no targets"

        if panel["type"] == "timeseries":
            # Absent uncertainty bands and ineligible CUSUM steps must remain
            # visible as gaps rather than interpolated across (WBS 4.6).
            assert panel["fieldConfig"]["defaults"]["custom"]["spanNulls"] is False

        for target in panel["targets"]:
            assert target["datasource"]["uid"] == EXPECTED_DATASOURCE_UID
            query = str(target["query"])
            assert _BUCKET_RE.findall(query) == [DEFAULT_BUCKET], (
                f"{dashboard_path.name} panel {panel['title']!r} queries wrong bucket"
            )
            assert _MEASUREMENT_FILTER_RE.findall(query) == [MEASUREMENT], (
                f"{dashboard_path.name} panel {panel['title']!r} queries wrong measurement"
            )
            assert "session_id" in query, (
                f"{dashboard_path.name} panel {panel['title']!r} does not filter by session_id"
            )
            referenced_fields = set(_FIELD_FILTER_RE.findall(query))
            assert referenced_fields, (
                f"{dashboard_path.name} panel {panel['title']!r} filters no _field"
            )
            unknown = referenced_fields - FIELD_NAMES
            assert not unknown, (
                f"{dashboard_path.name} panel {panel['title']!r} references unknown "
                f"fields {sorted(unknown)} (valid: {sorted(FIELD_NAMES)})"
            )

    assert len(panel_ids) == len(set(panel_ids)), f"duplicate panel ids in {dashboard_path.name}"
