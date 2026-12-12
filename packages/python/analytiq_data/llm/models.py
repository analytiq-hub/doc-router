from bson.objectid import ObjectId
import logging
import warnings
import litellm

# Suppress Pydantic deprecation warnings
warnings.filterwarnings("ignore", category=DeprecationWarning, module="pydantic")

logger = logging.getLogger(__name__)

import analytiq_data as ad

async def get_llm_model(analytiq_client, prompt_revid: str, organization_id: str | None = None) -> str:
    """
    Get the LLM model for a prompt

    Args:
        analytiq_client: The AnalytiqClient instance
        prompt_revid: The prompt revision ID

    Returns:
        The LLM model for the prompt
    """
    # Get the MongoDB client
    mongo = analytiq_client.mongodb_async
    db_name = analytiq_client.env
    db = mongo[db_name]
    collection = db["prompt_revisions"]

    prompt = await collection.find_one({"_id": ObjectId(prompt_revid)})
    prompt_model = prompt.get("model") if prompt else None
    # The prompt's model if it is an enabled model, otherwise the default model (logged).
    return await ad.llm.resolve_model(
        prompt_model, organization_id=organization_id, context=f"prompt {prompt_revid}"
    )

def is_chat_model(llm_model: str) -> bool:  
    """
    Check if the LLM model is a chat model

    Args:
        llm_model: The LLM model

    Returns:
        True if the LLM model is a chat model, False otherwise
    """
    try:
        model_info = litellm.get_model_info(llm_model)
        if model_info.get('mode') == 'chat':
            return True
        logger.info(f"Model {llm_model} is not a chat model")
    except Exception as e:
        logger.error(f"Error checking if {llm_model} is a chat model: {e}")

    return False

def is_embedding_model(llm_model: str) -> bool:
    """
    Check if the LLM model is an embedding model

    Args:
        llm_model: The LLM model

    Returns:
        True if the LLM model is an embedding model, False otherwise
    """
    try:
        model_info = litellm.get_model_info(llm_model)
        if model_info.get('mode') == 'embedding':
            return True
        logger.info(f"Model {llm_model} is not an embedding model")
    except Exception as e:
        logger.error(f"Error checking if {llm_model} is an embedding model: {e}")

    return False

def has_cost_information(llm_model: str) -> bool:
    """
    Check if the LLM model has cost information.
    Works for both chat models and embedding models.
    
    For chat models: requires max_input_tokens, max_output_tokens, 
                     input_cost_per_token, and output_cost_per_token
    For embedding models: requires max_input_tokens, input_cost_per_token, 
                          and output_vector_size (output_cost_per_token can be 0)
    """
    if llm_model not in litellm.model_cost.keys():
        logger.info(f"Model {llm_model} is not supported by litellm")
        return False

    max_input_tokens = litellm.model_cost[llm_model].get("max_input_tokens", 0)
    input_cost_per_token = litellm.model_cost[llm_model].get("input_cost_per_token", 0)

    # Check if it's a chat model
    if is_chat_model(llm_model):
        max_output_tokens = litellm.model_cost[llm_model].get("max_output_tokens", 0)
        output_cost_per_token = litellm.model_cost[llm_model].get("output_cost_per_token", 0)

        if max_input_tokens == 0 or max_output_tokens == 0 or input_cost_per_token == 0 or output_cost_per_token == 0:
            logger.info(f"Chat model {llm_model} is not supported - missing cost information")
            return False

        return True

    # Check if it's an embedding model
    if is_embedding_model(llm_model):
        # For embedding models, output_cost_per_token is typically 0
        # We need to check for output_vector_size instead of max_output_tokens
        try:
            model_info = litellm.get_model_info(llm_model)
            output_vector_size = model_info.get("output_vector_size")
            
            if max_input_tokens == 0 or input_cost_per_token == 0 or output_vector_size is None:
                logger.info(f"Embedding model {llm_model} is not supported - missing cost information or vector size")
                return False

            return True
        except Exception as e:
            logger.error(f"Error checking embedding model {llm_model} cost information: {e}")
            return False

    # If it's neither chat nor embedding, we don't support it
    logger.info(f"Model {llm_model} is neither a chat model nor an embedding model")
    return False

def is_supported_model(llm_model: str) -> bool:
    """
    Check if the LLM model is supported by litellm

    Args:
        llm_model: The LLM model

    Returns:
        True if the LLM model is supported by litellm, False otherwise
    """
    if llm_model not in ad.llm.get_supported_models():
        logger.info(f"Model {llm_model} is not in list of supported models")
        return False
    
    if not ad.llm.has_cost_information(llm_model):
        return False    
    
    return True