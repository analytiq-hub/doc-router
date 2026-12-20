"""The shared AsyncAWSClient follows changes to the stored AWS configuration (re-checked every 30 s)."""

from datetime import UTC, datetime

import pytest

import analytiq_data as ad
from analytiq_data.aws import aws_client as awsmod

pytestmark = pytest.mark.ci  # uv run tests ci: representative fast sample


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def cache(monkeypatch, test_db):
    """Empty client cache, a controllable clock, and AsyncAWSClient.init that only counts builds."""
    for d in (awsmod._async_aws_clients, awsmod._async_aws_client_fingerprints, awsmod._async_aws_client_checked_at):
        d.clear()
    clock = _Clock()
    monkeypatch.setattr(awsmod.time, "monotonic", clock)
    builds = []

    async def fake_init(self):
        builds.append(self)

    monkeypatch.setattr(awsmod.AsyncAWSClient, "init", fake_init)
    yield clock, builds
    for d in (awsmod._async_aws_clients, awsmod._async_aws_client_fingerprints, awsmod._async_aws_client_checked_at):
        d.clear()


async def _save_config(db, bucket: str) -> None:
    await db.cloud_config.update_one(
        {"type": "aws"},
        {"$set": {"type": "aws", "s3_bucket_name": bucket, "created_at": datetime.now(UTC)}},
        upsert=True,
    )


@pytest.mark.asyncio
async def test_client_rebuilt_after_config_change(test_db, cache):
    clock, builds = cache
    client = ad.common.get_analytiq_client()
    await _save_config(test_db, "bucket-a")

    first = await awsmod.get_aws_client_async(client)
    assert await awsmod.get_aws_client_async(client) is first
    assert len(builds) == 1

    # Changed, but within 30 s of the last check: still the cached client (no database read).
    await _save_config(test_db, "bucket-b")
    clock.t += 10
    assert await awsmod.get_aws_client_async(client) is first

    # After 30 s the change is seen and a new client is built.
    clock.t += 25
    second = await awsmod.get_aws_client_async(client)
    assert second is not first
    assert len(builds) == 2


@pytest.mark.asyncio
async def test_unchanged_config_keeps_client(test_db, cache):
    clock, builds = cache
    client = ad.common.get_analytiq_client()
    await _save_config(test_db, "bucket-a")

    first = await awsmod.get_aws_client_async(client)
    clock.t += 120
    assert await awsmod.get_aws_client_async(client) is first
    assert len(builds) == 1


@pytest.mark.asyncio
async def test_deleted_config_rebuilds_for_instance_role(test_db, cache):
    clock, builds = cache
    client = ad.common.get_analytiq_client()
    await _save_config(test_db, "bucket-a")
    first = await awsmod.get_aws_client_async(client)

    await test_db.cloud_config.delete_many({"type": "aws"})
    clock.t += 31
    assert await awsmod.get_aws_client_async(client) is not first
    assert len(builds) == 2
