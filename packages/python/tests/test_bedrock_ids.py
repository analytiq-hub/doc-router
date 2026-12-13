"""Bedrock model IDs computed from the region and scope (docs/aws_region_support_plan.md, section 2)."""

from unittest.mock import AsyncMock, MagicMock, patch

import litellm
import pytest
from botocore.exceptions import ClientError

import analytiq_data as ad
from analytiq_data.aws import regions as regions_mod

pytestmark = pytest.mark.ci


@pytest.mark.parametrize(
    "model, region, scope, expected",
    [
        ("anthropic.claude-sonnet-4-6", "eu-west-1", "geo", "eu.anthropic.claude-sonnet-4-6"),
        ("anthropic.claude-sonnet-4-6", "eu-west-1", "global", "global.anthropic.claude-sonnet-4-6"),
        ("anthropic.claude-sonnet-4-6", "us-east-1", "geo", "us.anthropic.claude-sonnet-4-6"),
        ("anthropic.claude-sonnet-4-6", "ca-central-1", "geo", "us.anthropic.claude-sonnet-4-6"),
        ("anthropic.claude-sonnet-4-6", "ap-southeast-2", "geo", "apac.anthropic.claude-sonnet-4-6"),
        ("anthropic.claude-sonnet-4-6", "us-gov-west-1", "geo", "us-gov.anthropic.claude-sonnet-4-6"),
        # No geography profile for the region: global.
        ("anthropic.claude-sonnet-4-6", "sa-east-1", "geo", "global.anthropic.claude-sonnet-4-6"),
        ("openai.gpt-6.2-sol", "us-west-2", "global", "global.openai.gpt-6.2-sol"),
        # Base models: the catalog name, whatever the scope.
        ("openai.gpt-oss-120b-1:0", "eu-west-1", "global", "openai.gpt-oss-120b-1:0"),
        ("mistral.mistral-large-3-675b-instruct", "us-east-1", "geo", "mistral.mistral-large-3-675b-instruct"),
        ("cohere.embed-v4:0", "us-east-1", "global", "cohere.embed-v4:0"),
        # Geography-only models: the geography profile even with scope global.
        ("mistral.pixtral-large-2502-v1:0", "eu-central-1", "global", "eu.mistral.pixtral-large-2502-v1:0"),
        # Old names with a prefix resolve to the catalog name first.
        ("us.anthropic.claude-sonnet-4-6", "eu-west-1", "geo", "eu.anthropic.claude-sonnet-4-6"),
        ("us.anthropic.claude-opus-4-6-v1", "us-east-1", "global", "global.anthropic.claude-opus-4-6-v1"),
        # Not a catalog model: unchanged.
        ("us.meta.llama-9", "us-east-1", "global", "us.meta.llama-9"),
    ],
)
def test_bedrock_invoke_id(model, region, scope, expected):
    assert ad.llm.bedrock_invoke_id(model, region, scope) == expected


def test_canonical_model():
    assert ad.llm.canonical_model("us.anthropic.claude-haiku-5-5") == "anthropic.claude-haiku-5-5"
    assert ad.llm.canonical_model("global.openai.gpt-6.3-astra") == "openai.gpt-6.3-astra"
    assert ad.llm.canonical_model("anthropic.claude-haiku-5-5") == "anthropic.claude-haiku-5-5"
    assert ad.llm.canonical_model("gpt-4o-mini") == "gpt-4o-mini"
    assert ad.llm.canonical_model("us.unknown.model") == "us.unknown.model"
    assert ad.llm.canonical_model(None) is None


def test_catalog_marks_match_litellm_and_the_provider_catalog():
    catalog = set(ad.llm.get_llm_providers()["bedrock"]["litellm_models_available"])
    assert catalog == set(ad.llm.BEDROCK_MODEL_KINDS), "every Bedrock catalog model needs a mark, and only those"
    known = litellm.models_by_provider["bedrock"]
    for model, kind in ad.llm.BEDROCK_MODEL_KINDS.items():
        assert model in known, f"{model} would be dropped at startup"
        if kind == "profile":
            assert f"global.{model}" in litellm.model_cost, f"{model}: no global profile"
        if kind == "geo":
            assert any(f"{g}.{model}" in litellm.model_cost for g in ("us", "eu", "apac")), model
    # New models are available but not enabled by default.
    enabled = ad.llm.get_llm_providers()["bedrock"]["litellm_models_enabled"]
    for model in ("openai.gpt-oss-120b-1:0", "openai.gpt-6.3-astra", "mistral.mistral-large-3-675b-instruct"):
        assert model not in enabled


@pytest.mark.asyncio
async def test_add_aws_params_computes_the_model_to_call():
    from analytiq_data.llm.llm_aws import add_aws_params

    fake = MagicMock(region_name="eu-west-1", litellm_credentials=AsyncMock(return_value={}))
    regions = {"bedrock": "eu-west-1", "bedrock_scope": "geo"}
    with patch("analytiq_data.aws.get_regions", AsyncMock(return_value=regions)), \
            patch("analytiq_data.aws.get_aws_client_async", AsyncMock(return_value=fake)):
        chat = {"model": "us.anthropic.claude-sonnet-4-6", "messages": []}
        await add_aws_params(MagicMock(env="test"), chat)
        assert chat["model"] == "bedrock/converse/eu.anthropic.claude-sonnet-4-6"
        assert chat["aws_region_name"] == "eu-west-1"

        embedding = {"model": "cohere.embed-v4:0", "input": ["text"]}
        await add_aws_params(MagicMock(env="test"), embedding)
        assert embedding["model"] == "bedrock/cohere.embed-v4:0"

        other = {"model": "bedrock/some-custom-id", "messages": []}
        await add_aws_params(MagicMock(env="test"), other)
        assert other["model"] == "bedrock/some-custom-id"


@pytest.mark.asyncio
async def test_old_prefixed_names_still_resolve(test_db):
    await test_db.llm_providers.delete_many({})
    await test_db.system_settings.delete_many({})
    await test_db.llm_providers.insert_one({
        "name": "bedrock", "litellm_provider": "bedrock", "enabled": True,
        "litellm_models_available": ["anthropic.claude-haiku-5-5", "anthropic.claude-sonnet-4-6"],
        "litellm_models_enabled": ["anthropic.claude-haiku-5-5", "anthropic.claude-sonnet-4-6"],
    })
    # A prompt saved with the old name runs on the catalog model, not on the default.
    assert await ad.llm.resolve_model("us.anthropic.claude-sonnet-4-6") == "anthropic.claude-sonnet-4-6"
    # A default model setting saved with the old name still counts.
    await ad.system.settings.update_system_settings(default_llm_model="us.anthropic.claude-sonnet-4-6")
    assert await ad.llm.default_model() == "anthropic.claude-sonnet-4-6"


@pytest.mark.asyncio
async def test_provider_sync_maps_old_chat_agent_names(test_db):
    await test_db.llm_providers.delete_many({})
    config = ad.llm.get_llm_providers()["bedrock"]
    await test_db.llm_providers.insert_one({
        **config, "name": "bedrock", "enabled": True,
        "litellm_models_available": ["us.anthropic.claude-sonnet-4-6"],
        "litellm_models_enabled": ["us.anthropic.claude-sonnet-4-6"],
        "litellm_models_chat_agent": ["us.anthropic.claude-sonnet-4-6", "us.anthropic.claude-opus-5-5"],
    })
    await ad.llm.providers.setup_llm_providers(ad.common.get_analytiq_client())
    doc = await test_db.llm_providers.find_one({"name": "bedrock"})
    assert set(doc["litellm_models_chat_agent"]) == {"anthropic.claude-sonnet-4-6", "anthropic.claude-opus-5-5"}
    assert doc["enabled"] is True
    assert not any(m.startswith("us.") for m in doc["litellm_models_available"] + doc["litellm_models_enabled"])


# --- Bedrock in the setup check -------------------------------------------------------------------


class FakeBedrock:
    def __init__(self, profiles, availability):
        self.profiles = profiles
        self.availability = availability

    async def list_inference_profiles(self, **kwargs):
        return {"inferenceProfileSummaries": [{"inferenceProfileId": p} for p in self.profiles]}

    async def get_foundation_model_availability(self, modelId):
        answer = self.availability.get(modelId, {
            "regionAvailability": "AVAILABLE", "authorizationStatus": "AUTHORIZED",
            "entitlementAvailability": "AVAILABLE", "agreementAvailability": {"status": "AVAILABLE"},
        })
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.mark.asyncio
async def test_setup_check_bedrock(test_db, monkeypatch):
    from tests.test_aws_setup_check import FakeAws, healthy_services

    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    monkeypatch.setattr(regions_mod, "_bucket_region_failed_at", {})
    await test_db.cloud_config.insert_one({"type": "aws", "s3_bucket_name": "b", "region": "eu-west-1",
                                           "bedrock_scope": "geo"})
    await test_db.llm_providers.delete_many({})
    await test_db.llm_providers.insert_one({
        "name": "bedrock", "litellm_provider": "bedrock", "enabled": True,
        "litellm_models_enabled": [
            "anthropic.claude-sonnet-4-6",          # eu. profile offered: OK
            "openai.gpt-6.2-sol",                   # no eu. profile: fails
            "openai.gpt-oss-120b-1:0",              # base, not offered in eu-west-1: fails
            "mistral.mistral-large-3-675b-instruct",  # base, not subscribed yet: a note
            "cohere.embed-v4:0",                    # base, OK
        ],
    })
    bedrock = FakeBedrock(
        profiles=["eu.anthropic.claude-sonnet-4-6", "us.openai.gpt-6.2-sol"],
        availability={
            # The base model is not offered in the region, but its profile is: still callable.
            "anthropic.claude-sonnet-4-6": {"regionAvailability": "NOT_AVAILABLE", "authorizationStatus": "AUTHORIZED",
                                            "entitlementAvailability": "AVAILABLE",
                                            "agreementAvailability": {"status": "AVAILABLE"}},
            "openai.gpt-oss-120b-1:0": {"regionAvailability": "NOT_AVAILABLE", "authorizationStatus": "AUTHORIZED",
                                        "entitlementAvailability": "AVAILABLE",
                                        "agreementAvailability": {"status": "AVAILABLE"}},
            "mistral.mistral-large-3-675b-instruct": {"regionAvailability": "AVAILABLE",
                                                      "authorizationStatus": "AUTHORIZED",
                                                      "entitlementAvailability": "AVAILABLE",
                                                      "agreementAvailability": {"status": "NOT_AVAILABLE"}},
        },
    )
    services = healthy_services(bedrock=bedrock)
    regions_called = []

    async def get_client(analytiq_client, region_name="us-east-1"):
        regions_called.append(region_name)
        return FakeAws(services)

    monkeypatch.setattr(ad.aws, "get_aws_client_async", get_client)
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    checks = {c["name"]: c for c in result["checks"]}

    assert checks["Bedrock"]["status"] == "ok"
    assert "anthropic.claude-sonnet-4-6 as eu.anthropic.claude-sonnet-4-6" in checks["Bedrock"]["detail"]
    assert "cohere.embed-v4:0" in checks["Bedrock"]["detail"]
    assert "eu.openai.gpt-6.2-sol cannot be called from eu-west-1" in checks["Bedrock openai.gpt-6.2-sol"]["detail"]
    assert "not offered in this region" in checks["Bedrock openai.gpt-oss-120b-1:0"]["detail"]
    # AWS Marketplace subscription not active: a note with the fix that is known to work.
    mistral = checks["Bedrock mistral.mistral-large-3-675b-instruct"]
    assert mistral["status"] == "warning" and "NOT_AVAILABLE" in mistral["detail"]
    assert "Bedrock console" in mistral["fix"]
    assert "mistral.mistral-large-3-675b-instruct" in checks["Bedrock"]["detail"]
    assert not result["ok"]  # GPT-6.2-sol and GPT-OSS still fail


@pytest.mark.asyncio
async def test_setup_check_without_bedrock_has_no_bedrock_lines(test_db, monkeypatch):
    from tests.test_aws_setup_check import FakeAws, healthy_services

    monkeypatch.setattr(regions_mod, "_bucket_regions", {})
    await test_db.cloud_config.insert_one({"type": "aws", "s3_bucket_name": "b"})
    await test_db.llm_providers.delete_many({})
    await test_db.llm_providers.insert_one({"name": "bedrock", "litellm_provider": "bedrock", "enabled": False,
                                            "litellm_models_enabled": ["anthropic.claude-sonnet-4-6"]})
    services = healthy_services()
    monkeypatch.setattr(ad.aws, "get_aws_client_async", AsyncMock(return_value=FakeAws(services)))
    result = await ad.aws.run_setup_check(ad.common.get_analytiq_client())
    assert not any(c["name"].startswith("Bedrock") for c in result["checks"])


@pytest.mark.parametrize(
    "status, problem, note",
    [
        ("AVAILABLE", "", ""),
        ("NOT_AVAILABLE", "", "not active"),
        ("PENDING", "", "being set up"),
        ("ERROR", "subscription failed", ""),
    ],
)
def test_bedrock_subscription_states(status, problem, note):
    from analytiq_data.aws.setup_check import _availability_problem, _subscription_note

    availability = {"regionAvailability": "AVAILABLE", "authorizationStatus": "AUTHORIZED",
                    "entitlementAvailability": "AVAILABLE",
                    "agreementAvailability": {"status": status, "errorMessage": "card declined"}}
    assert (problem in _availability_problem(availability, need_region=True)) and \
        (bool(problem) == bool(_availability_problem(availability, need_region=True)))
    assert (note in _subscription_note(availability)) and (bool(note) == bool(_subscription_note(availability)))
