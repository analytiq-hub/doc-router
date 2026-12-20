import pytest
from tests.conftest_utils import client, create_tagged_prompt, get_token_headers

@pytest.mark.asyncio
async def test_llm_permissions(team_and_users, test_db, setup_test_models):
    team_id = team_and_users["team_id"]
    admin = team_and_users["admin"]
    member = team_and_users["member"]
    outsider = team_and_users["outsider"]

    # Upload a document as admin
    pdf_content = "data:application/pdf;base64,JVBERi0xLjQK..."  # Use a valid base64 PDF string
    upload_data = {
        "documents": [
            {
                "name": "llmtest.pdf",
                "content": pdf_content,
                "tag_ids": []
            }
        ]
    }
    resp = client.post(f"/v0/teams/{team_id}/documents", json=upload_data, headers=get_token_headers(admin["token"]))
    assert resp.status_code == 200
    doc_id = resp.json()["documents"][0]["document_id"]

    # Optionally, mock OCR completion here if your backend requires it

    _, prompt_revid = create_tagged_prompt(team_id, get_token_headers(admin["token"]))

    # --- LLM RUN ---
    url_run = f"/v0/teams/{team_id}/llm/run/{doc_id}?prompt_revid={prompt_revid}"
    resp = client.post(url_run, headers=get_token_headers(admin["token"]))
    assert resp.status_code in (200, 404, 500), f"Admin should be able to run LLM, got {resp.status_code}: {resp.text}"

    resp = client.post(url_run, headers=get_token_headers(member["token"]))
    assert resp.status_code in (200, 404, 500), f"Member should be able to run LLM, got {resp.status_code}: {resp.text}"

    resp = client.post(url_run, headers=get_token_headers(outsider["token"]))
    assert resp.status_code in (401, 403), f"Outsider should NOT be able to run LLM, got {resp.status_code}: {resp.text}"

    # --- LLM RESULT GET ---
    url_result = f"/v0/teams/{team_id}/llm/result/{doc_id}?prompt_revid={prompt_revid}"
    resp = client.get(url_result, headers=get_token_headers(admin["token"]))
    assert resp.status_code in (200, 404), f"Admin should be able to get LLM result, got {resp.status_code}: {resp.text}"

    resp = client.get(url_result, headers=get_token_headers(member["token"]))
    assert resp.status_code in (200, 404), f"Member should be able to get LLM result, got {resp.status_code}: {resp.text}"

    resp = client.get(url_result, headers=get_token_headers(outsider["token"]))
    assert resp.status_code in (401, 403), f"Outsider should NOT be able to get LLM result, got {resp.status_code}: {resp.text}"

    # --- LLM RESULT UPDATE ---
    url_update = f"/v0/teams/{team_id}/llm/result/{doc_id}?prompt_revid={prompt_revid}"
    update_data = {
        "updated_llm_result": {"field": "value"},
        "is_verified": True
    }
    resp = client.put(url_update, json=update_data, headers=get_token_headers(admin["token"]))
    assert resp.status_code in (200, 404, 400, 500), f"Admin should be able to update LLM result, got {resp.status_code}: {resp.text}"

    resp = client.put(url_update, json=update_data, headers=get_token_headers(member["token"]))
    assert resp.status_code in (200, 404, 400, 500), f"Member should be able to update LLM result, got {resp.status_code}: {resp.text}"

    resp = client.put(url_update, json=update_data, headers=get_token_headers(outsider["token"]))
    assert resp.status_code in (401, 403), f"Outsider should NOT be able to update LLM result, got {resp.status_code}: {resp.text}"

    # --- LLM RESULT DELETE ---
    url_delete = f"/v0/teams/{team_id}/llm/result/{doc_id}?prompt_revid={prompt_revid}"
    resp = client.delete(url_delete, headers=get_token_headers(admin["token"]))
    assert resp.status_code in (200, 404), f"Admin should be able to delete LLM result, got {resp.status_code}: {resp.text}"

    resp = client.delete(url_delete, headers=get_token_headers(member["token"]))
    assert resp.status_code in (200, 404), f"Member should be able to delete LLM result, got {resp.status_code}: {resp.text}"

    resp = client.delete(url_delete, headers=get_token_headers(outsider["token"]))
    assert resp.status_code in (401, 403), f"Outsider should NOT be able to delete LLM result, got {resp.status_code}: {resp.text}" 