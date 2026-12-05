# SPDX-License-Identifier: MIT
"""Fix wave of the grade-routing review: internal address equal to the external one, the
internal status wording, and the model name sent to the internal endpoint."""

from __future__ import annotations

import dataclasses

from fastapi.testclient import TestClient

from ontology import doctor, model_route
from ontology.config import Settings
from ontology.web import app as web
from tests.test_providers_api import offline  # noqa: F401 - fixture
from tests.test_providers_cli import fakes  # noqa: F401 - fixture (envfile needs it)
from tests.test_settings_api import API, envfile, stubs  # noqa: F401 - fixtures

SAME = "https://llm.example.com/v1"


def _same(**kw) -> Settings:
    base = dict(
        chat_provider="openai",
        openai_base_url=SAME,
        external_max_grade="S",
        internal_chat_model="local-model",
        internal_base_url="https://LLM.example.com:443/other",  # same scheme, host and port
        data_grades=True,
    )
    base.update(kw)
    return dataclasses.replace(Settings.from_env(), **base)


def test_internal_address_equal_to_the_external_one_refuses_above_the_limit():
    s = _same()
    assert model_route.internal_is_external(s)
    route = model_route.decide("C", s)
    assert (route.target, route.reason) == ("refuse", "internal_is_external")
    assert "address" in model_route.model_refusal(route, s)
    assert model_route.decide("S", s).target == "external"  # within the limit: unchanged


def test_a_different_port_or_another_chat_provider_is_not_the_same_endpoint():
    assert (
        model_route.decide("C", _same(internal_base_url="https://llm.example.com:8443/v1")).target
        == "internal"
    )
    assert model_route.decide("C", _same(chat_provider="ollama")).target == "internal"
    assert not model_route.internal_is_external(_same(chat_provider="claude"))


def test_routing_off_ignores_the_address_check():
    s = _same(external_max_grade="")
    assert model_route.decide("C", s) == model_route.Route("external", "")
    assert model_route.routing_warnings(s) == []


def test_warning_status_and_doctor_name_the_problem():
    s = _same()
    assert "internal_is_external" in model_route.routing_warnings(s)
    check = doctor.check_model_routing(s)
    assert check.status == "WARN" and "internal is external" in check.detail
    assert "ONTOLOGY_INTERNAL_BASE_URL" in check.remedy
    ok = _same(internal_base_url="http://gpu:8000/v1")
    assert "internal_is_external" not in model_route.routing_warnings(ok)


def test_refusal_detail_carries_the_reason():
    s = _same()
    detail = model_route.refusal_detail(s, "C", "model_not_allowed", "chat")
    assert detail["reason"] == "internal_is_external"
    assert model_route.refusal_error_fields(s, "C")["reason"] == "internal_is_external"


def test_settings_save_rejects_an_internal_address_equal_to_the_external_one(envfile, stubs):  # noqa: F811
    c = TestClient(web.create_app(Settings.from_env()))
    res = c.put(
        API,
        json={
            "chat_provider": "openai",
            "openai_base_url": SAME,
            "external_max_grade": "S",
            "internal_chat_model": "m",
            "internal_base_url": SAME,
        },
    )
    assert res.status_code == 400, res.text
    assert "internal_is_external" in res.text
    assert "ONTOLOGY_INTERNAL_BASE_URL" not in envfile.read_text()
