"""Regression tests for BUG-09: PolicyRegistry.update_policy nested PolicyRuleConfig validation."""

from datetime import datetime, timezone
from fastapi.testclient import TestClient

from src.api import create_app
from src.policies import PolicyRegistry, get_default_policies
from src.schemas import PolicyRuleConfig, PolicyUpdateRequest


def test_1_policy_configuration_update_preserves_model_type() -> None:
    registry = PolicyRegistry(get_default_policies())
    updated = registry.update_policy(
        "POL-ASR-001",
        PolicyUpdateRequest(
            rule_config=PolicyRuleConfig(
                rule_key="asr_uncertainty",
                params={"min_confidence": 0.70, "require_confidence": True},
            )
        ),
    )
    assert updated.version == 2
    assert isinstance(updated.rule_config, PolicyRuleConfig)
    assert updated.rule_config.rule_key == "asr_uncertainty"
    assert updated.rule_config.params["require_confidence"] is True


def test_2_verification_after_update_returns_200_no_error(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "bug09_t2.db"))
    client = TestClient(app)

    upd = client.put(
        "/api/policies/POL-ASR-001",
        json={
            "rule_config": {
                "rule_key": "asr_uncertainty",
                "params": {"min_confidence": 0.65, "require_confidence": True},
            }
        },
    )
    assert upd.status_code == 200

    ing = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "t2-e0",
                    "call_id": "t2-call",
                    "sequence_number": 0,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your EMI is due.",
                }
            ]
        },
    )
    assert ing.status_code == 200
    app.state.pipeline.store.close()


def test_3_asr_confidence_required_missing_confidence_returns_uncertain(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "bug09_t3.db"))
    client = TestClient(app)

    client.put(
        "/api/policies/POL-ASR-001",
        json={
            "rule_config": {
                "rule_key": "asr_uncertainty",
                "params": {"min_confidence": 0.65, "require_confidence": True},
            }
        },
    )
    ing = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "t3-e0",
                    "call_id": "t3-call",
                    "sequence_number": 0,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your EMI is 5000.",
                }
            ]
        },
    )
    assert ing.status_code == 200
    findings = ing.json()["findings"]
    assert len(findings) == 1
    assert findings[0]["policy_id"] == "POL-ASR-001"
    assert findings[0]["policy_version"] == 2
    assert findings[0]["outcome"] == "UNCERTAIN"
    app.state.pipeline.store.close()


def test_4_asr_confidence_optional_missing_confidence_returns_safe(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "bug09_t4.db"))
    client = TestClient(app)

    upd = client.put(
        "/api/policies/POL-ASR-001",
        json={
            "rule_config": {
                "rule_key": "asr_uncertainty",
                "params": {"min_confidence": 0.65, "require_confidence": False},
            }
        },
    )
    assert upd.status_code == 200

    ing = client.post(
        "/api/events/ingest",
        json={
            "events": [
                {
                    "event_id": "t4-e0",
                    "call_id": "t4-call",
                    "sequence_number": 0,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "speaker": "agent",
                    "event_type": "transcript_turn",
                    "text": "Your EMI is 5000.",
                }
            ]
        },
    )
    assert ing.status_code == 200
    assert ing.json()["findings_count"] == 0
    app.state.pipeline.store.close()


def test_5_invalid_rule_config_returns_422_and_does_not_store(tmp_path) -> None:
    app = create_app(db_path=str(tmp_path / "bug09_t5.db"))
    client = TestClient(app)

    bad = client.put(
        "/api/policies/POL-ASR-001",
        json={"rule_config": {"rule_key": "", "params": "not-a-dict"}},
    )
    assert bad.status_code == 422

    pols = client.get("/api/policies?include_history=true").json()["policies"]
    asr_versions = [p for p in pols if p["policy_id"] == "POL-ASR-001"]
    assert len(asr_versions) == 1
    assert asr_versions[0]["version"] == 1
    app.state.pipeline.store.close()


def test_6_policy_versioning_preserves_v1_and_validates_v2() -> None:
    registry = PolicyRegistry(get_default_policies())
    v2 = registry.update_policy(
        "POL-ASR-001",
        PolicyUpdateRequest(
            rule_config=PolicyRuleConfig(
                rule_key="asr_uncertainty",
                params={"min_confidence": 0.80, "require_confidence": True},
            )
        ),
    )
    v1 = registry.get_policy("POL-ASR-001", version=1)
    assert v1 is not None and v1.version == 1
    assert isinstance(v1.rule_config, PolicyRuleConfig)
    assert v1.rule_config.params.get("require_confidence", False) is False

    assert v2.version == 2
    assert isinstance(v2.rule_config, PolicyRuleConfig)
    assert v2.rule_config.params["min_confidence"] == 0.80


def test_7_unrelated_enabled_toggle_keeps_rule_config_typed() -> None:
    registry = PolicyRegistry(get_default_policies())
    v2 = registry.update_policy("POL-ASR-001", PolicyUpdateRequest(enabled=False))
    assert v2.enabled is False
    assert isinstance(v2.rule_config, PolicyRuleConfig)
    assert v2.rule_config.rule_key == "asr_uncertainty"
