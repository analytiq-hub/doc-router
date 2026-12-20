import pytest
import json
import secrets
from unittest.mock import patch, AsyncMock, Mock
from datetime import datetime, UTC
from bson import ObjectId
from tests.conftest_utils import client, get_auth_headers, get_token_headers
import analytiq_data as ad


@pytest.fixture
def sysadmin_auth_headers(mock_auth):
    """Platform sysadmin auth for /v0/account/* admin-only LLM routes."""
    return get_auth_headers()


class MockLLMResponse:
    """Mock LLM response object that mimics litellm response structure"""
    def __init__(self, content="Test response from mocked LLM", finish_reason="stop"):
        self.id = "chatcmpl-test123"
        self.object = "chat.completion"
        self.choices = [MockChoice(content, finish_reason)]
        self.usage = MockUsage()


class MockChoice:
    """Mock choice object"""
    def __init__(self, content, finish_reason="stop"):
        self.message = MockMessage(content)
        self.finish_reason = finish_reason


class MockMessage:
    """Mock message object"""
    def __init__(self, content):
        self.role = "assistant"
        self.content = content


class MockUsage:
    """Mock usage object"""
    def __init__(self):
        self.prompt_tokens = 10
        self.completion_tokens = 20
        self.total_tokens = 30


class MockStreamChunk:
    """Mock streaming chunk that mimics litellm streaming response"""
    def __init__(self, content, finish_reason=None):
        self.choices = [MockStreamChoice(content, finish_reason)]


class MockStreamChoice:
    """Mock streaming choice"""
    def __init__(self, content, finish_reason=None):
        self.delta = MockStreamDelta(content)
        self.finish_reason = finish_reason


class MockStreamDelta:
    """Mock streaming delta"""
    def __init__(self, content):
        self.content = content


async def mock_stream_generator(test_chunks):
    """Generate mock streaming chunks"""
    for chunk in test_chunks:
        yield MockStreamChunk(chunk)
    # Final chunk with empty content to signal completion
    yield MockStreamChunk("", "stop")


@pytest.mark.asyncio
async def test_llm_chat_admin_only_access(team_and_users, setup_test_models, test_db, mock_auth):
    """Test that only admins can access the LLM chat endpoint"""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]
    member = team_and_users["member"]
    outsider = team_and_users["outsider"]

    # Test request payload
    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Hello, how are you?"}
        ],
        "temperature": 0.7,
        "stream": False
    }

    # Test admin access (should work)
    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Hello! I'm doing well, thank you for asking.")
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=get_auth_headers())
        assert resp.status_code == 200, f"Admin should be able to access LLM chat, got {resp.status_code}: {resp.text}"
        
        response_data = resp.json()
        assert "choices" in response_data
        assert response_data["choices"][0]["message"]["content"] == "Hello! I'm doing well, thank you for asking."

    from app.main import app

    app.dependency_overrides.clear()

    # Test member access (should be forbidden - sysadmin-only account endpoint)
    resp = client.post("/v0/account/llm/run", json=chat_request, headers=get_token_headers(member["session_token"]))
    assert resp.status_code == 403, f"Member should NOT be able to access LLM chat, got {resp.status_code}: {resp.text}"

    # Test outsider access (should be forbidden)
    resp = client.post("/v0/account/llm/run", json=chat_request, headers=get_token_headers(outsider["session_token"]))
    assert resp.status_code == 403, f"Outsider should NOT be able to access LLM chat, got {resp.status_code}: {resp.text}"

    # Test unauthenticated access
    resp = client.post("/v0/account/llm/run", json=chat_request)
    assert resp.status_code == 401, f"Unauthenticated request should be rejected, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_llm_chat_non_streaming_response(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test non-streaming LLM chat response"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": "What is 2 + 2?"}
        ],
        "temperature": 0.3,
        "max_tokens": 100,
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_response = MockLLMResponse("2 + 2 equals 4.", "stop")
        mock_llm.return_value = mock_response
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 200
        
        response_data = resp.json()
        
        # Verify response structure
        assert "id" in response_data
        assert response_data["object"] == "chat.completion"
        assert "created" in response_data
        assert response_data["model"] == "gpt-4o-mini"
        
        # Verify choices
        assert len(response_data["choices"]) == 1
        choice = response_data["choices"][0]
        assert choice["index"] == 0
        assert choice["message"]["role"] == "assistant"
        assert choice["message"]["content"] == "2 + 2 equals 4."
        assert choice["finish_reason"] == "stop"
        
        # Verify usage stats
        assert "usage" in response_data
        usage = response_data["usage"]
        assert usage["prompt_tokens"] == 10
        assert usage["completion_tokens"] == 20
        assert usage["total_tokens"] == 30
        
        # Verify the mock was called with correct parameters
        mock_llm.assert_called_once()
        call_args = mock_llm.call_args[1]
        assert call_args["model"] == "gpt-4o-mini"
        assert call_args["temperature"] == 0.1  # get_temperature() overwrites request temperature
        assert call_args["max_tokens"] == 100
        assert len(call_args["messages"]) == 2
        assert call_args["messages"][0]["role"] == "system"
        assert call_args["messages"][1]["role"] == "user"


@pytest.mark.asyncio
async def test_llm_chat_streaming_response(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test streaming LLM chat response"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Count to 3"}
        ],
        "temperature": 0.7,
        "stream": True
    }

    test_chunks = ["1", ", ", "2", ", ", "3"]

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = mock_stream_generator(test_chunks)
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 200
        
        # Verify streaming response headers
        assert resp.headers["content-type"] == "text/plain; charset=utf-8"
        assert "cache-control" in resp.headers
        assert resp.headers["cache-control"] == "no-cache"
        
        # Parse streaming response
        response_text = resp.text
        lines = response_text.strip().split('\n\n')
        
        # Verify we get the expected chunks
        received_chunks = []
        done_received = False
        
        for line in lines:
            if line.startswith('data: '):
                try:
                    data = json.loads(line[6:])  # Remove 'data: ' prefix
                    if data.get('done'):
                        done_received = True
                    elif 'chunk' in data:
                        received_chunks.append(data['chunk'])
                except json.JSONDecodeError:
                    pass
        
        # Verify we received all expected chunks
        assert received_chunks == test_chunks, f"Expected {test_chunks}, got {received_chunks}"
        assert done_received, "Should receive a 'done' signal"
        
        # Verify the mock was called with streaming enabled
        mock_llm.assert_called_once()
        call_args = mock_llm.call_args[1]
        assert call_args["stream"] is True


@pytest.mark.asyncio
async def test_llm_chat_streaming_error_handling(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test error handling in streaming responses"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "This should cause an error"}
        ],
        "stream": True
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        # Make the mock raise an exception
        mock_llm.side_effect = Exception("Mocked LLM error")
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 200  # Streaming responses return 200 even with errors
        
        # Parse streaming response to check for error
        response_text = resp.text
        lines = response_text.strip().split('\n\n')
        
        error_received = False
        for line in lines:
            if line.startswith('data: '):
                try:
                    data = json.loads(line[6:])
                    if 'error' in data:
                        error_received = True
                        assert "Mocked LLM error" in data['error']
                except json.JSONDecodeError:
                    pass
        
        assert error_received, "Should receive an error in streaming response"


@pytest.mark.asyncio
async def test_llm_chat_invalid_model(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test error handling for invalid model"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "invalid-model-that-does-not-exist",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False
    }

    resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
    assert resp.status_code == 400
    
    response_data = resp.json()
    assert "Invalid model" in response_data["detail"]


@pytest.mark.asyncio
async def test_llm_chat_missing_messages(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test validation for missing required fields"""
    admin = team_and_users["admin"]

    # Missing messages field
    chat_request = {
        "model": "gpt-4o-mini",
        "stream": False
    }

    resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
    assert resp.status_code == 422  # Validation error


@pytest.mark.asyncio
async def test_llm_chat_empty_messages(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test validation for empty messages array"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [],
        "stream": False
    }

    resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
    assert resp.status_code == 500  # LLM provider validation error


@pytest.mark.asyncio
async def test_llm_chat_with_all_parameters(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test LLM chat with all optional parameters"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {"role": "user", "content": "Tell me about Python"}
        ],
        "max_tokens": 50,
        "temperature": 0.2,
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Python is a programming language.")
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 200
        
        # Verify all parameters were passed to litellm
        mock_llm.assert_called_once()
        call_args = mock_llm.call_args[1]
        assert call_args["model"] == "gpt-4o-mini"
        assert call_args["max_tokens"] == 50
        assert call_args["temperature"] == 0.1  # get_temperature() overwrites request temperature


@pytest.mark.asyncio
async def test_llm_chat_non_streaming_error_handling(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test error handling in non-streaming responses"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "This should cause an error"}
        ],
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.side_effect = Exception("Mocked LLM error")
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 500
        
        response_data = resp.json()
        assert "Error processing LLM request" in response_data["detail"]
        assert "Mocked LLM error" in response_data["detail"]


@pytest.mark.asyncio
async def test_llm_chat_conversation_context(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test LLM chat with conversation context (multiple messages)"""
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "My name is Alice"},
            {"role": "assistant", "content": "Hello Alice! Nice to meet you."},
            {"role": "user", "content": "What's my name?"}
        ],
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Your name is Alice.")
        
        resp = client.post("/v0/account/llm/run", json=chat_request, headers=sysadmin_auth_headers)
        assert resp.status_code == 200
        
        # Verify all messages were passed to litellm
        mock_llm.assert_called_once()
        call_args = mock_llm.call_args[1]
        assert len(call_args["messages"]) == 3
        assert call_args["messages"][0]["content"] == "My name is Alice"
        assert call_args["messages"][1]["content"] == "Hello Alice! Nice to meet you."
        assert call_args["messages"][2]["content"] == "What's my name?"


# Team-level LLM Chat Tests
@pytest.mark.asyncio
async def test_llm_chat_team_admin_only_access(team_and_users, setup_test_models, test_db, mock_auth):
    """Team LLM chat is platform sysadmin-only (same as account LLM run)."""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]
    member = team_and_users["member"]
    outsider = team_and_users["outsider"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Hello, team LLM!"}
        ],
        "temperature": 0.7,
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Hello from team LLM!")
        resp = client.post(
            f"/v0/teams/{team_id}/llm/run",
            json=chat_request,
            headers=get_auth_headers(),
        )
        assert resp.status_code == 200, f"Sysadmin should access team LLM chat, got {resp.status_code}: {resp.text}"
        response_data = resp.json()
        assert "choices" in response_data
        assert response_data["choices"][0]["message"]["content"] == "Hello from team LLM!"

    from app.main import app

    app.dependency_overrides.clear()

    resp = client.post(
        f"/v0/teams/{team_id}/llm/run",
        json=chat_request,
        headers=get_token_headers(admin["token"]),
    )
    assert resp.status_code == 403, f"Team admin without sysadmin should be forbidden, got {resp.status_code}: {resp.text}"

    resp = client.post(
        f"/v0/teams/{team_id}/llm/run",
        json=chat_request,
        headers=get_token_headers(member["token"]),
    )
    assert resp.status_code == 403, f"Member should NOT access team LLM chat, got {resp.status_code}: {resp.text}"

    resp = client.post(f"/v0/teams/{team_id}/llm/run", json=chat_request, headers=get_token_headers(outsider["token"]))
    assert resp.status_code == 403, f"Outsider should NOT be able to access team LLM chat, got {resp.status_code}: {resp.text}"

    # Test unauthenticated access
    resp = client.post(f"/v0/teams/{team_id}/llm/run", json=chat_request)
    assert resp.status_code == 401, f"Unauthenticated request should be rejected, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_llm_chat_team_streaming_response(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test streaming LLM chat response via team endpoint"""
    team_id = team_and_users["team_id"]

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Count to 5 via team endpoint"}
        ],
        "temperature": 0.7,
        "stream": True
    }

    test_chunks = ["1", ", ", "2", ", ", "3", ", ", "4", ", ", "5"]

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = mock_stream_generator(test_chunks)
        
        resp = client.post(
            f"/v0/teams/{team_id}/llm/run",
            json=chat_request,
            headers=sysadmin_auth_headers,
        )
        assert resp.status_code == 200
        
        # Verify streaming response headers
        assert resp.headers["content-type"] == "text/plain; charset=utf-8"
        assert resp.headers["cache-control"] == "no-cache"
        
        # Parse streaming response
        response_text = resp.text
        lines = response_text.strip().split('\n\n')
        
        # Verify we get the expected chunks
        received_chunks = []
        done_received = False
        
        for line in lines:
            if line.startswith('data: '):
                try:
                    data = json.loads(line[6:])  # Remove 'data: ' prefix
                    if data.get('done'):
                        done_received = True
                    elif 'chunk' in data:
                        received_chunks.append(data['chunk'])
                except json.JSONDecodeError:
                    pass
        
        # Verify we received all expected chunks
        assert received_chunks == test_chunks, f"Expected {test_chunks}, got {received_chunks}"
        assert done_received, "Should receive a 'done' signal"
        
        # Verify the mock was called with streaming enabled
        mock_llm.assert_called_once()
        call_args = mock_llm.call_args[1]
        assert call_args["stream"] is True


@pytest.mark.asyncio
async def test_llm_chat_team_invalid_model(team_and_users, setup_test_models, test_db, sysadmin_auth_headers):
    """Test error handling for invalid model via team endpoint"""
    team_id = team_and_users["team_id"]

    chat_request = {
        "model": "invalid-team-model",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False
    }

    resp = client.post(
        f"/v0/teams/{team_id}/llm/run",
        json=chat_request,
        headers=sysadmin_auth_headers,
    )
    assert resp.status_code == 400
    
    response_data = resp.json()
    assert "Invalid model" in response_data["detail"]


@pytest.mark.asyncio
async def test_llm_chat_team_wrong_team(team_and_users, setup_test_models, test_db, mock_auth):
    """Sysadmin team LLM run is not scoped to team membership (path team id is contextual only)."""
    fake_team_id = str(ObjectId())

    chat_request = {
        "model": "gpt-4o-mini",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False
    }

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("OK")
        resp = client.post(
            f"/v0/teams/{fake_team_id}/llm/run",
            json=chat_request,
            headers=get_auth_headers(),
        )
        assert resp.status_code == 200, resp.text


@pytest.mark.asyncio 
async def test_llm_chat_account_vs_team_endpoints(team_and_users, setup_test_models, test_db, mock_auth):
    """Test that both account and team endpoints work with appropriate tokens"""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]

    chat_request = {
        "model": "gpt-4o-mini", 
        "messages": [
            {"role": "user", "content": "Endpoint comparison test"}
        ],
        "stream": False
    }

    # Test both endpoints separately to verify they work
    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Account endpoint response")
        
        resp_account = client.post(
            "/v0/account/llm/run",
            json=chat_request,
            headers=get_auth_headers(),
        )
        assert resp_account.status_code == 200
        account_data = resp_account.json()
        
        assert "choices" in account_data
        assert account_data["choices"][0]["message"]["content"] == "Account endpoint response"
        mock_llm.assert_called_once()

    with patch('litellm.acompletion', new_callable=AsyncMock) as mock_llm:
        mock_llm.return_value = MockLLMResponse("Team endpoint response")

        resp_team = client.post(
            f"/v0/teams/{team_id}/llm/run",
            json=chat_request,
            headers=get_auth_headers(),
        )
        assert resp_team.status_code == 200
        team_data = resp_team.json()
        
        assert "choices" in team_data
        assert team_data["choices"][0]["message"]["content"] == "Team endpoint response"
        mock_llm.assert_called_once()


@pytest.mark.asyncio
async def test_list_team_llm_models(team_and_users, setup_test_models, test_db):
    """Test listing enabled LLM models for a team"""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]
    member = team_and_users["member"]
    outsider = team_and_users["outsider"]
    
    # Add additional test providers with different enabled states
    import analytiq_data as ad
    from datetime import datetime, UTC
    
    # Add a disabled provider (should not appear in results)
    disabled_provider = {
        "name": "Anthropic",
        "display_name": "Anthropic",
        "litellm_provider": "anthropic",
        "litellm_models_available": ["claude-3-5-sonnet-20241022", "claude-3-opus-20240229"],
        "litellm_models_enabled": ["claude-3-5-sonnet-20241022"],
        "enabled": False,
        "token": ad.crypto.encrypt_secret("test-token"),
        "token_created_at": datetime.now(UTC)
    }
    await test_db.llm_providers.insert_one(disabled_provider)
    
    # Add another enabled provider
    enabled_provider_2 = {
        "name": "Google",
        "display_name": "Google",
        "litellm_provider": "gemini",
        "litellm_models_available": ["gemini/gemini-2.0-flash", "gemini/gemini-pro"],
        "litellm_models_enabled": ["gemini/gemini-2.0-flash"],  # Only one enabled
        "enabled": True,
        "token": ad.crypto.encrypt_secret("test-token"),
        "token_created_at": datetime.now(UTC)
    }
    await test_db.llm_providers.insert_one(enabled_provider_2)
    
    # Test admin access (should work)
    resp = client.get(f"/v0/teams/{team_id}/llm/models", headers=get_token_headers(admin["token"]))
    assert resp.status_code == 200, f"Admin should be able to list team LLM models, got {resp.status_code}: {resp.text}"
    
    response_data = resp.json()
    assert "models" in response_data
    assert isinstance(response_data["models"], list)
    
    # Should only include enabled models from enabled providers
    models = response_data["models"]
    assert "gpt-4o-mini" in models, "Should include enabled OpenAI model"
    assert "gpt-4o" in models, "Should include enabled OpenAI model"
    assert "gemini/gemini-2.0-flash" in models, "Should include enabled Gemini model"
    assert "gemini/gemini-pro" not in models, "Should NOT include disabled Gemini model"
    assert "claude-3-5-sonnet-20241022" not in models, "Should NOT include models from disabled provider"
    
    # Test member access (should work - all team members can see available models)
    resp = client.get(f"/v0/teams/{team_id}/llm/models", headers=get_token_headers(member["token"]))
    assert resp.status_code == 200, f"Member should be able to list team LLM models, got {resp.status_code}: {resp.text}"
    
    member_response = resp.json()
    assert "models" in member_response
    assert len(member_response["models"]) == len(models), "Member should see same models as admin"
    
    # Test outsider access (should be forbidden)
    resp = client.get(f"/v0/teams/{team_id}/llm/models", headers=get_token_headers(outsider["token"]))
    assert resp.status_code == 403, f"Outsider should NOT be able to list team LLM models, got {resp.status_code}: {resp.text}"
    
    # Test unauthenticated access
    resp = client.get(f"/v0/teams/{team_id}/llm/models")
    assert resp.status_code == 401, f"Unauthenticated request should be rejected, got {resp.status_code}: {resp.text}"


@pytest.mark.asyncio
async def test_list_team_llm_models_exclude_embeddings(team_and_users, setup_test_models, test_db):
    """Flow LLM pickers request all enabled models except embeddings."""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]

    import analytiq_data as ad

    await test_db.llm_providers.update_one(
        {"name": "OpenAI"},
        {
            "$set": {
                "litellm_models_enabled": ["gpt-4o-mini", "text-embedding-3-small"],
                "litellm_models_chat_agent": ["gpt-4o-mini"],
            }
        },
    )

    with patch.object(ad.llm, "is_embedding_model", side_effect=lambda m: m == "text-embedding-3-small"):
        resp = client.get(
            f"/v0/teams/{team_id}/llm/models",
            params={"exclude_embeddings": True},
            headers=get_token_headers(admin["token"]),
        )

    assert resp.status_code == 200, resp.text
    models = resp.json()["models"]
    assert "gpt-4o-mini" in models
    assert "text-embedding-3-small" not in models


@pytest.mark.asyncio
async def test_list_team_llm_models_no_enabled_providers(team_and_users, test_db):
    """Test listing LLM models when no providers are enabled"""
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]
    
    # Ensure no enabled providers exist
    await test_db.llm_providers.delete_many({"enabled": True})
    
    resp = client.get(f"/v0/teams/{team_id}/llm/models", headers=get_token_headers(admin["token"]))
    assert resp.status_code == 200, f"Should return empty list when no providers enabled, got {resp.status_code}: {resp.text}"
    
    response_data = resp.json()
    assert "models" in response_data
    assert response_data["models"] == [], "Should return empty list when no providers enabled"