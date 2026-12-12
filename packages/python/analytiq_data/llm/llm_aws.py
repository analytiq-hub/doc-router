"""
AWS Bedrock parameter injection for litellm acompletion / aembedding calls.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


async def add_aws_params(analytiq_client, params: dict) -> None:
    """
    For ``bedrock`` models: fetch AWS credentials and inject
    ``aws_access_key_id``, ``aws_secret_access_key``, and ``aws_region_name``; for catalog models, set
    ``model`` to the ID to call in the Bedrock region and scope (``analytiq_data/llm/bedrock.py``):
    ``bedrock/converse/<id>`` for chat, ``bedrock/<id>`` for embeddings (``input`` in params).

    Args:
        analytiq_client: Used to retrieve the AWS client with credentials.
        params: litellm params dict to mutate in-place.
    """
    import analytiq_data as ad

    regions = await ad.aws.get_regions(analytiq_client)
    aws_client = await ad.aws.get_aws_client_async(analytiq_client, region_name=regions["bedrock"])
    model = params.get("model")
    if ad.llm.is_bedrock_catalog_model(model):
        params["model"] = ad.llm.bedrock_litellm_model(
            model, regions["bedrock"], regions["bedrock_scope"], embedding="input" in params
        )
        logger.debug(f"add_aws_params: {model} -> {params['model']}")
    if aws_client.aws_access_key_id and aws_client.aws_secret_access_key:
        params["aws_access_key_id"] = aws_client.aws_access_key_id
        params["aws_secret_access_key"] = aws_client.aws_secret_access_key
    else:
        # No static keys configured — let litellm's boto3 resolve the default
        # credential chain (env vars, instance profile).
        logger.debug("add_aws_params: no static AWS keys; using default credential chain")
    params["aws_region_name"] = aws_client.region_name
    logger.debug(f"add_aws_params: region={aws_client.region_name}")
