#! /usr/bin/env python3

import os
from docrouter_sdk import DocRouterClient

DOCROUTER_TEAM_ID = os.getenv("DOCROUTER_TEAM_ID")
if not DOCROUTER_TEAM_ID:
    raise ValueError("DOCROUTER_TEAM_ID is not set")

DOCROUTER_URL = os.getenv("DOCROUTER_URL", "http://localhost:8000")
if not DOCROUTER_URL:
    raise ValueError("DOCROUTER_URL is not set")

DOCROUTER_TEAM_API_TOKEN = os.getenv("DOCROUTER_TEAM_API_TOKEN")
if not DOCROUTER_TEAM_API_TOKEN:
    raise ValueError("DOCROUTER_TEAM_API_TOKEN is not set")

# Initialize the client
client = DocRouterClient(
    base_url=DOCROUTER_URL,            # Replace with your DocRouter URL
    api_token=DOCROUTER_TEAM_API_TOKEN  # Replace with your team API token
)

# Example: List documents
team_id = DOCROUTER_TEAM_ID  # Replace with your team ID
documents = client.documents.list(team_id)
print(f"Found {documents.total_count} documents")

# Example: List tags
tags = client.tags.list(team_id)
print(f"Found {tags.total_count} tags")
