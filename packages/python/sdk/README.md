# DocRouter Python SDK

A Python client library for the Document Router API.

## Quick Start
* Install from PyPI (recommended):
  ```bash
  pip install docrouter-sdk
  ```
* Get your DocRouter team ID from the URL, e.g. `https://app.docrouter.ai/teams/<docrouter_team_id>`
* Create a team token. 
* Run the `basic_docrouter_client.py` example:
  ```bash
  export DOCROUTER_URL="https://app.docrouter.ai/fastapi"
  # export DOCROUTER_URL="http://localhost:8000" # for local development
  export DOCROUTER_TEAM_ID=<docrouter_team_id>
  export DOCROUTER_TEAM_API_TOKEN=<docrouter_team_api_token> 
  python packages/python/sdk/examples/basic_docrouter_client.py
```

## Installation

### From PyPI (production)
```bash
pip install docrouter-sdk
```

### From TestPyPI (pre-release validation)
```bash
pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ docrouter-sdk
```

### Local editable install (development)
```bash
cd packages/python/sdk
pip install -e .
```

## Usage

```python
from docrouter_sdk import DocRouterClient

# Initialize the client
client = DocRouterClient(
    base_url="https://api.analytiq.ai",  # Replace with your API URL
    api_token="your_api_token"           # Replace with your API token
)

# Working with documents
team_id = "your_team_id"

# List documents
documents = client.documents.list(team_id)
print(f"Found {documents.total_count} documents")

# Upload a document
import base64
with open("sample.pdf", "rb") as f:
    content = base64.b64encode(f.read()).decode("utf-8")

result = client.documents.upload(team_id, [{
    "name": "sample.pdf",
    "content": content,
    "tag_ids": []
}])
print(f"Uploaded document: {result['documents'][0]['document_id']}")

# Get OCR text from a document
document_id = "document_id_here"
ocr_text = client.ocr.get_text(team_id, document_id)
print(f"OCR Text: {ocr_text[:100]}...")

# Run LLM analysis with one of your prompts (its revision ID, from client.prompts.list)
prompt_revid = "prompt_revision_id_here"
result = client.llm.run(team_id, document_id, prompt_revid)
print(f"LLM Analysis status: {result.status}")

# Working with schemas
schemas = client.schemas.list(team_id)
print(f"Found {schemas.total_count} schemas")

# Working with prompts
prompts = client.prompts.list(team_id)
print(f"Found {prompts.total_count} prompts")

# Working with tags
tags = client.tags.list(team_id)
print(f"Found {tags.total_count} tags")
```

## API Modules

The client library provides the following API modules:

### Documents API

```python
# List documents
response = client.documents.list(team_id, skip=0, limit=10, tag_ids=["tag1", "tag2"])

# Get a document
document = client.documents.get(team_id, document_id)

# Update a document
client.documents.update(team_id, document_id, document_name="New Name", tag_ids=["tag1"])

# Delete a document
client.documents.delete(team_id, document_id)
```

### OCR API

```python
# Get OCR blocks
blocks = client.ocr.get_blocks(team_id, document_id)

# Get OCR text
text = client.ocr.get_text(team_id, document_id, page_num=1)

# Get OCR metadata
metadata = client.ocr.get_metadata(team_id, document_id)
print(f"Number of pages: {metadata.n_pages}")
```

### LLM API

```python
# List LLM models
models = client.llm.list_models()

# Run LLM analysis
result = client.llm.run(team_id, document_id, prompt_revid=prompt_revid, force=False)

# Get LLM result
llm_result = client.llm.get_result(team_id=team_id, document_id=document_id, prompt_revid=prompt_revid)

# Update LLM result
updated_result = client.llm.update_result(
    team_id, 
    document_id,
    updated_llm_result={"key": "value"},
    prompt_revid=prompt_revid,
    is_verified=True
)

# Delete LLM result
client.llm.delete_result(team_id, document_id, prompt_revid=prompt_revid)
```

### Schemas API

```python
# Create a schema
schema_config = {
    "name": "Invoice Schema",
    "response_format": {
        "type": "json_schema",
        "json_schema": {
            "name": "invoice_extraction",
            "schema": {
                "type": "object",
                "properties": {
                    "invoice_date": {
                        "type": "string",
                        "description": "invoice date"
                    }
                },
                "required": ["invoice_date"],
                "additionalProperties": False
            },
            "strict": True
        }
    }
}
new_schema = client.schemas.create(team_id, schema_config)

# List schemas
schemas = client.schemas.list(team_id)

# Get a schema
schema = client.schemas.get(team_id, schema_id)

# Update a schema
updated_schema = client.schemas.update(team_id, schema_id, schema_config)

# Delete a schema
client.schemas.delete(team_id, schema_id)

# Validate data against a schema
validation_result = client.schemas.validate(team_id, schema_id, {"invoice_date": "2023-01-01"})
```

### Prompts API

```python
# Create a prompt
prompt_config = {
    "name": "Invoice Extractor",
    "content": "Extract the following fields from the invoice...",
    "schema_id": "schema_id_here",
    "schema_version": 1,
    "tag_ids": ["tag1", "tag2"],
    "model": "gpt-4o-mini"
}
new_prompt = client.prompts.create(team_id, prompt_config)

# List prompts
prompts = client.prompts.list(team_id, document_id="doc_id", tag_ids=["tag1"])

# Get a prompt
prompt = client.prompts.get(team_id, prompt_id)

# Update a prompt
updated_prompt = client.prompts.update(team_id, prompt_id, prompt_config)

# Delete a prompt
client.prompts.delete(team_id, prompt_id)
```

### Cases API

```python
# Create and list cases (server assigns case_id; names may repeat)
case = client.cases.create(team_id, {"name": "Claim CLM-100"})
case_id = case.case_id
cases = client.cases.list(team_id, case_id_search="Claim")

# Assign documents
client.cases.assign_documents(team_id, case_id, ["doc-id-1"])

# Case-scoped LLM run (queues worker job; returns 202)
queued = client.cases.start_llm_run(team_id, case_id, prompt_id="...")
results = client.cases.get_llm_results(team_id, case_id, prompt_id="...")
```

### Tags API

```python
# Create a tag
tag_config = {
    "name": "Invoices",
    "color": "#FF5733",
    "description": "All invoice documents"
}
new_tag = client.tags.create(team_id, tag_config)

# List tags
tags = client.tags.list(team_id)

# Update a tag
updated_tag = client.tags.update(team_id, tag_id, tag_config)

# Delete a tag
client.tags.delete(team_id, tag_id)
```

## Error Handling

The client handles API errors by raising exceptions with detailed error messages:

```python
try:
    result = client.documents.get(team_id, "invalid_id")
except Exception as e:
    print(f"API Error: {str(e)}")
```

## License

Apache Software 2.0
