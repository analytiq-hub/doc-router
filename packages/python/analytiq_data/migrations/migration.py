import asyncio
import pickle
import socket
from datetime import datetime, UTC, timedelta
import os
import logging

from pymongo.errors import DuplicateKeyError
from motor.motor_asyncio import AsyncIOMotorGridFSBucket

import analytiq_data as ad
from analytiq_data.kb_search_index_ensure import ensure_all_kb_search_indexes
from analytiq_data.kb_search_indexes import kb_lexical_search_index_definition

logger = logging.getLogger(__name__)

LOCK_TTL_SECONDS = 300        # stale lock expires after 5 minutes
LOCK_RETRY_INTERVAL_SECONDS = 2

class Migration:
    def __init__(self, description: str):
        self.description = description
        # Version will be set when migrations are loaded
        self.version = None
        
    async def up(self, db) -> bool:
        """Execute the migration"""
        raise NotImplementedError
        
    async def down(self, db) -> bool:
        """Revert the migration"""
        raise NotImplementedError

async def get_current_version(db) -> int:
    """Get the current schema version"""
    migration_doc = await db.migrations.find_one(
        {"_id": "schema_version"},
        sort=[("version", -1)]
    )
    return migration_doc["version"] if migration_doc else 0


async def schema_migrations_pending(db, target_version: int | None = None) -> bool:
    """True when the database schema version is behind the code target (no lock)."""
    if target_version is None:
        target_version = len(MIGRATIONS)
    current_version = await get_current_version(db)
    return current_version < target_version


async def _acquire_migration_lock(db, holder: str) -> bool:
    """Try once to acquire the distributed migration lock. Returns True on success."""
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=LOCK_TTL_SECONDS)
    try:
        await db.migration_lock.insert_one({
            "_id": "migration_lock",
            "locked_at": now,
            "expires_at": expires_at,
            "holder": holder,
        })
        return True
    except DuplicateKeyError:
        # Lock exists — atomically steal it if it has expired
        result = await db.migration_lock.find_one_and_update(
            {"_id": "migration_lock", "expires_at": {"$lt": now}},
            {"$set": {"locked_at": now, "expires_at": expires_at, "holder": holder}},
            return_document=True,
        )
        return result is not None


async def _release_migration_lock(db, holder: str) -> None:
    """Release the lock if we still hold it."""
    await db.migration_lock.delete_one({"_id": "migration_lock", "holder": holder})


async def run_migrations(analytiq_client, target_version: int = None) -> None:
    """
    Run all pending migrations, protected by a distributed blocking MongoDB lock.

    After migrations finish (regardless of schema delta), in-flight job queue claims are
    released via ``ad.queue.queue.release_all_in_flight_queue_claims``; that step is not
    a versioned migration and does not advance ``schema_version``.

    Index reconcile (``ad.mongodb.reconcile_indexes``) and the KB search index ensure run under
    the migration lock on every invocation, including when the schema version is already current
    (a restored dump carries the schema version but not the search indexes).
    """
    db = analytiq_client.mongodb_async[analytiq_client.env]

    if target_version is None:
        target_version = len(MIGRATIONS)

    # Release any jobs stuck in ``processing`` from a previous deploy, before running
    # schema migrations or index reconcile. Runs on every deploy regardless of schema delta.
    await ad.queue.release_all_in_flight_queue_claims(db)

    holder = socket.gethostname()
    logger.info(f"Acquiring migration lock (holder={holder})...")

    # Block until we acquire the lock (index reconcile runs under lock even when schema is current).
    while True:
        if await _acquire_migration_lock(db, holder):
            break
        logger.info(
            f"Migration lock held by another process. "
            f"Retrying in {LOCK_RETRY_INTERVAL_SECONDS}s..."
        )
        await asyncio.sleep(LOCK_RETRY_INTERVAL_SECONDS)

    logger.info(f"Migration lock acquired by {holder}.")

    try:
        current_version = await get_current_version(db)
        logger.info(f"Db current version: {current_version}, target version: {target_version}")

        if target_version > current_version:
            # Run migrations up
            for migration in MIGRATIONS[current_version:target_version]:
                logger.info(f"Running migration {migration.version}: {migration.description}")
                success = await migration.up(db)
                if success:
                    await db.migrations.update_one(
                        {"_id": "schema_version"},
                        {
                            "$set": {
                                "version": migration.version,
                                "updated_at": datetime.now(UTC)
                            }
                        },
                        upsert=True
                    )
                else:
                    raise Exception(f"Migration {migration.version} failed")

        elif target_version < current_version:
            # Run migrations down
            for migration in reversed(MIGRATIONS[target_version:current_version]):
                logger.info(f"Reverting migration {migration.version}")
                success = await migration.down(db)
                if success:
                    await db.migrations.update_one(
                        {"_id": "schema_version"},
                        {
                            "$set": {
                                "version": migration.version - 1,
                                "updated_at": datetime.now(UTC)
                            }
                        }
                    )
                else:
                    raise Exception(f"Migration revert {migration.version} failed")
        else:
            logger.info(f"Db already at version {current_version}, no migrations needed.")

        await ad.mongodb.reconcile_indexes(db)
        await _ensure_kb_search_indexes_every_run(db)

    except Exception as e:
        logger.error(f"Migration failed: {e}")
        raise
    finally:
        await _release_migration_lock(db, holder)
        logger.info(f"Migration lock released by {holder}.")

async def _ensure_kb_search_indexes_every_run(db) -> None:
    """Recreate missing KB search indexes (after a restore or lost mongot storage).

    Never fails the migration: with mongot down the app must still start; search then reports the
    missing index and the next migrate (or the next index of a document) restores it.
    """
    try:
        summary = await ensure_all_kb_search_indexes(db)
        if summary.get("created"):
            logger.info(f"Restored missing KB search indexes: {summary}")
    except Exception as e:
        logger.warning(f"Could not check KB search indexes (is mongot running?): {e}")


# Example migration for OCR key renaming
class OcrKeyMigration(Migration):
    def __init__(self):
        super().__init__(description="Rename OCR keys from _list to _json")
        
    async def up(self, db) -> bool:
        try:
            cursor = db["ocr.files"].find({"filename": {"$regex": "_list$"}})
            async for doc in cursor:
                old_key = doc["filename"]
                new_key = old_key.replace("_list", "_json")
                await db["ocr.files"].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"filename": new_key}}
                )
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False
            
    async def down(self, db) -> bool:
        try:
            cursor = db["ocr.files"].find({"filename": {"$regex": "_json$"}})
            async for doc in cursor:
                old_key = doc["filename"]
                new_key = old_key.replace("_json", "_list")
                await db["ocr.files"].update_one(
                    {"_id": doc["_id"]},
                    {"$set": {"filename": new_key}}
                )
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

class LlmResultFieldsMigration(Migration):
    def __init__(self):
        super().__init__(description="Add new fields to LLM results")
        
    async def up(self, db) -> bool:
        """Add updated_llm_result, is_edited, is_verified, created_at, updated_at fields"""
        try:
            current_time = datetime.now(UTC)
            
            # Find all documents in llm.runs collection
            cursor = db["llm.runs"].find({})
            async for doc in cursor:
                update_fields = {}
                
                # Add updated_llm_result if missing
                if "updated_llm_result" not in doc:
                    update_fields["updated_llm_result"] = doc["llm_result"]
                
                # Add timestamps if missing
                if "created_at" not in doc:
                    update_fields["created_at"] = current_time
                if "updated_at" not in doc:
                    update_fields["updated_at"] = current_time
                    
                # Add status flags if missing
                if "is_edited" not in doc:
                    update_fields["is_edited"] = False
                if "is_verified" not in doc:
                    update_fields["is_verified"] = False
                
                # Only update if there are missing fields
                if update_fields:
                    await db["llm.runs"].update_one(
                        {"_id": doc["_id"]},
                        {"$set": update_fields}
                    )
            
            return True
            
        except Exception as e:
            logger.error(f"LLM results migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Remove added fields"""
        try:
            await db["llm.runs"].update_many(
                {},
                {
                    "$unset": {
                        "updated_llm_result": "",
                        "is_edited": "",
                        "is_verified": "",
                        "created_at": "",
                        "updated_at": ""
                    }
                }
            )
            return True
            
        except Exception as e:
            logger.error(f"LLM results migration revert failed: {e}")
            return False

# Add this new migration class
class SchemaJsonSchemaMigration(Migration):
    def __init__(self):
        super().__init__(description="Convert schemas to JsonSchema format")
        
    def convert_to_json_schema(self, fields):
        """Convert old field format to JsonSchema format"""
        json_schema = {
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False
        }
        
        for field in fields:
            field_name = field["name"]
            field_type = field["type"]
            
            # Convert Python/Pydantic types to JSON Schema types
            if field_type == "str":
                json_type = "string"
            elif field_type == "int":
                json_type = "integer"
            elif field_type == "float":
                json_type = "number"
            elif field_type == "bool":
                json_type = "boolean"
            else:
                json_type = "string"
            
            json_schema["properties"][field_name] = {
                "type": json_type,
                "description": field_name.replace("_", " ")
            }
            json_schema["required"].append(field_name)
        
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "document_extraction",
                "schema": json_schema,
                "strict": True
            }
        }
        
    async def up(self, db) -> bool:
        """Convert existing schemas to JsonSchema format"""
        try:
            cursor = db.schemas.find({})
            async for schema in cursor:
                # Convert fields to JsonSchema
                json_schema = self.convert_to_json_schema(schema["fields"])
                
                # Update the document
                await db.schemas.update_one(
                    {"_id": schema["_id"]},
                    {
                        "$set": {
                            "json_schema": json_schema,
                            "schema_format": "json_schema"
                        },
                        "$unset": {"fields": ""}
                    }
                )
            return True
            
        except Exception as e:
            logger.error(f"Schema migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Convert JsonSchema back to old format"""
        try:
            cursor = db.schemas.find({"schema_format": "json_schema"})
            async for schema in cursor:
                json_schema = schema.get("json_schema", {})
                properties = json_schema.get("json_schema", {}).get("schema", {}).get("properties", {})
                
                fields = []
                for field_name, field_def in properties.items():
                    field_type = field_def["type"]
                    if field_type == "string":
                        field_type = "str"
                    elif field_type == "integer":
                        field_type = "int"
                    elif field_type == "number":
                        field_type = "float"
                    elif field_type == "boolean":
                        field_type = "bool"
                    
                    fields.append({
                        "name": field_name,
                        "type": field_type
                    })
                
                await db.schemas.update_one(
                    {"_id": schema["_id"]},
                    {
                        "$set": {"fields": fields},
                        "$unset": {
                            "json_schema": "",
                            "schema_format": ""
                        }
                    }
                )
            return True
            
        except Exception as e:
            logger.error(f"Schema migration revert failed: {e}")
            return False

class RenameJsonSchemaToResponseFormat(Migration):
    def __init__(self):
        super().__init__(description="Rename json_schema field to response_format in schemas collection")

    async def up(self, db) -> bool:
        try:
            # Update all documents in schemas collection
            result = await db.schemas.update_many(
                {"json_schema": {"$exists": True}},
                [
                    {
                        "$set": {
                            "response_format": "$json_schema",
                            "json_schema": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Updated {result.modified_count} schemas")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Revert the changes
            result = await db.schemas.update_many(
                {"response_format": {"$exists": True}},
                [
                    {
                        "$set": {
                            "json_schema": "$response_format",
                            "response_format": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted {result.modified_count} schemas")
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

class RemoveSchemaFormatField(Migration):
    def __init__(self):
        super().__init__(description="Remove redundant schema_format field from schemas collection")

    async def up(self, db) -> bool:
        try:
            result = await db.schemas.update_many(
                {"schema_format": {"$exists": True}},
                {"$unset": {"schema_format": ""}}
            )
            logger.info(f"Removed schema_format field from {result.modified_count} schemas")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Restore schema_format field to 'json_schema' for all documents
            result = await db.schemas.update_many(
                {},
                {"$set": {"schema_format": "json_schema"}}
            )
            logger.info(f"Restored schema_format field to {result.modified_count} schemas")
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

# Add this new migration class
class AddStableIdentifiers(Migration):
    def __init__(self):
        super().__init__(description="Add stable schema_id and prompt_id fields to schemas and prompts")
        
    async def up(self, db) -> bool:
        """Add schema_id and prompt_id fields"""
        try:
            # First, get existing normalized IDs to avoid duplicates
            existing_schema_ids = set()
            existing_prompt_ids = set()
            
            async for doc in db.schema_versions.find({}):
                existing_schema_ids.add(doc["_id"])
                
            async for doc in db.prompt_versions.find({}):
                existing_prompt_ids.add(doc["_id"])
            
            # Process schema_versions collection
            schema_versions_cursor = db.schema_versions.find({})
            to_delete_schema_ids = []
            to_insert_schema_docs = []
            schema_id_map = {}  # original_id -> normalized_id
            
            async for version_doc in schema_versions_cursor:
                original_id = version_doc["_id"]
                base_id = original_id.lower().replace(" ", "_")
                
                # Ensure ID uniqueness
                normalized_id = base_id
                counter = 1
                while normalized_id in existing_schema_ids and normalized_id != original_id:
                    normalized_id = f"{base_id}_{counter}"
                    counter += 1
                
                existing_schema_ids.add(normalized_id)
                schema_id_map[original_id] = normalized_id
                
                if normalized_id != original_id:
                    to_delete_schema_ids.append(original_id)
                    to_insert_schema_docs.append({
                        "_id": normalized_id,
                        "version": version_doc["version"]
                    })
            
            # Process prompt_versions collection
            prompt_versions_cursor = db.prompt_versions.find({})
            to_delete_prompt_ids = []
            to_insert_prompt_docs = []
            prompt_id_map = {}  # original_id -> normalized_id
            
            async for version_doc in prompt_versions_cursor:
                original_id = version_doc["_id"]
                base_id = original_id.lower().replace(" ", "_")
                
                # Ensure ID uniqueness
                normalized_id = base_id
                counter = 1
                while normalized_id in existing_prompt_ids and normalized_id != original_id:
                    normalized_id = f"{base_id}_{counter}"
                    counter += 1
                
                existing_prompt_ids.add(normalized_id)
                prompt_id_map[original_id] = normalized_id
                
                if normalized_id != original_id:
                    to_delete_prompt_ids.append(original_id)
                    to_insert_prompt_docs.append({
                        "_id": normalized_id,
                        "version": version_doc["version"]
                    })
            
            # Insert new documents first (to avoid conflicts if IDs already normalized)
            for doc in to_insert_schema_docs:
                try:
                    await db.schema_versions.insert_one(doc)
                except Exception as e:
                    logger.warning(f"Could not insert schema version {doc['_id']}: {e}")
            
            for doc in to_insert_prompt_docs:
                try:
                    await db.prompt_versions.insert_one(doc)
                except Exception as e:
                    logger.warning(f"Could not insert prompt version {doc['_id']}: {e}")
            
            # Then delete old documents
            for old_id in to_delete_schema_ids:
                try:
                    await db.schema_versions.delete_one({"_id": old_id})
                except Exception as e:
                    logger.warning(f"Could not delete schema version {old_id}: {e}")
            
            for old_id in to_delete_prompt_ids:
                try:
                    await db.prompt_versions.delete_one({"_id": old_id})
                except Exception as e:
                    logger.warning(f"Could not delete prompt version {old_id}: {e}")
            
            # Add schema_id to schemas
            schemas_cursor = db.schemas.find({"schema_id": {"$exists": False}})
            schema_names_processed = set()
            
            async for schema in schemas_cursor:
                schema_name = schema["name"]
                
                if schema_name not in schema_names_processed:
                    # Get normalized ID from map or create if not exists
                    if schema_name in schema_id_map:
                        schema_id = schema_id_map[schema_name]
                    else:
                        base_id = schema_name.lower().replace(" ", "_")
                        schema_id = base_id
                        counter = 1
                        while schema_id in existing_schema_ids and schema_id != schema_name:
                            schema_id = f"{base_id}_{counter}"
                            counter += 1
                    
                    schema_names_processed.add(schema_name)
                    
                    # Update all versions of this schema with the same schema_id
                    await db.schemas.update_many(
                        {"name": schema_name},
                        {"$set": {"schema_id": schema_id}}
                    )
            
            # Add prompt_id to prompts
            prompts_cursor = db.prompts.find({"prompt_id": {"$exists": False}})
            prompt_names_processed = set()
            
            async for prompt in prompts_cursor:
                prompt_name = prompt["name"]
                
                if prompt_name not in prompt_names_processed:
                    # Get normalized ID from map or create if not exists
                    if prompt_name in prompt_id_map:
                        prompt_id = prompt_id_map[prompt_name]
                    else:
                        base_id = prompt_name.lower().replace(" ", "_")
                        prompt_id = base_id
                        counter = 1
                        while prompt_id in existing_prompt_ids and prompt_id != prompt_name:
                            prompt_id = f"{base_id}_{counter}"
                            counter += 1
                    
                    prompt_names_processed.add(prompt_name)
                    
                    # Update all versions with prompt_id
                    update_doc = {"prompt_id": prompt_id}
                    
                    # Also update schema_id if schema_name exists
                    if "schema_name" in prompt and prompt["schema_name"]:
                        if prompt["schema_name"] in schema_id_map:
                            update_doc["schema_id"] = schema_id_map[prompt["schema_name"]]
                        else:
                            schema_id = prompt["schema_name"].lower().replace(" ", "_")
                            update_doc["schema_id"] = schema_id
                    
                    await db.prompts.update_many(
                        {"name": prompt_name},
                        {"$set": update_doc}
                    )
            
            return True
            
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Remove schema_id and prompt_id fields"""
        try:
            # Get mappings of ids to names
            schema_id_to_name = {}
            prompt_id_to_name = {}
            
            async for schema in db.schemas.find({"schema_id": {"$exists": True}}):
                schema_id_to_name[schema["schema_id"]] = schema["name"]
            
            async for prompt in db.prompts.find({"prompt_id": {"$exists": True}}):
                prompt_id_to_name[prompt["prompt_id"]] = prompt["name"]
            
            # Collect version entries to restore
            schema_versions_to_restore = []
            existing_schema_versions = set()
            
            async for version_doc in db.schema_versions.find({}):
                schema_id = version_doc["_id"]
                if schema_id in schema_id_to_name:
                    schema_name = schema_id_to_name[schema_id]
                    if schema_name not in existing_schema_versions:
                        schema_versions_to_restore.append({
                            "_id": schema_name,
                            "version": version_doc["version"]
                        })
                        existing_schema_versions.add(schema_name)
            
            prompt_versions_to_restore = []
            existing_prompt_versions = set()
            
            async for version_doc in db.prompt_versions.find({}):
                prompt_id = version_doc["_id"]
                if prompt_id in prompt_id_to_name:
                    prompt_name = prompt_id_to_name[prompt_id]
                    if prompt_name not in existing_prompt_versions:
                        prompt_versions_to_restore.append({
                            "_id": prompt_name,
                            "version": version_doc["version"]
                        })
                        existing_prompt_versions.add(prompt_name)
            
            # Insert new documents before removing old ones
            for doc in schema_versions_to_restore:
                try:
                    await db.schema_versions.insert_one(doc)
                except Exception as e:
                    logger.warning(f"Could not insert schema version with original name {doc['_id']}: {e}")
            
            for doc in prompt_versions_to_restore:
                try:
                    await db.prompt_versions.insert_one(doc)
                except Exception as e:
                    logger.warning(f"Could not insert prompt version with original name {doc['_id']}: {e}")
            
            # Remove new normalized version entries 
            for schema_id in schema_id_to_name.keys():
                try:
                    await db.schema_versions.delete_one({"_id": schema_id})
                except Exception as e:
                    logger.warning(f"Could not delete schema version {schema_id}: {e}")
            
            for prompt_id in prompt_id_to_name.keys():
                try:
                    await db.prompt_versions.delete_one({"_id": prompt_id})
                except Exception as e:
                    logger.warning(f"Could not delete prompt version {prompt_id}: {e}")
            
            # Remove fields from schemas and prompts
            await db.schemas.update_many(
                {"schema_id": {"$exists": True}},
                {"$unset": {"schema_id": ""}}
            )
            
            await db.prompts.update_many(
                {
                    "$or": [
                        {"prompt_id": {"$exists": True}},
                        {"schema_id": {"$exists": True}}
                    ]
                },
                {
                    "$unset": {
                        "prompt_id": "",
                        "schema_id": ""
                    }
                }
            )
            
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

# Add migration to rename the 'version' field to 'prompt_version' in prompts collection
class RenamePromptVersion(Migration):
    def __init__(self):
        super().__init__(description="Rename version field to prompt_version in prompts collection")

    async def up(self, db) -> bool:
        try:
            # Update all documents in prompts collection
            result = await db.prompts.update_many(
                {},
                [
                    {
                        "$set": {
                            "prompt_version": "$version",
                            "version": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Updated {result.modified_count} prompts")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Revert the changes
            result = await db.prompts.update_many(
                {},
                [
                    {
                        "$set": {
                            "version": "$prompt_version",
                            "prompt_version": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted {result.modified_count} prompts")
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

# Add a migration to rename 'version' to 'schema_version' in schemas collection
class RenameSchemaVersion(Migration):
    def __init__(self):
        super().__init__(description="Rename version to schema_version in schemas collection")
    
    async def up(self, db) -> bool:
        try:
            # Update all documents in schemas collection
            async for schema in db.schemas.find({}):
                await db.schemas.update_one(
                    {"_id": schema["_id"]},
                    {"$rename": {"version": "schema_version"}}
                )
            
            # Update all documents in schema_versions collection
            async for doc in db.schema_versions.find({}):
                await db.schema_versions.update_one(
                    {"_id": doc["_id"]},
                    {"$rename": {"version": "schema_version"}}
                )
            
            return True
        except Exception as e:
            logger.error(f"Schema version rename migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        try:
            # Revert changes
            async for schema in db.schemas.find({}):
                await db.schemas.update_one(
                    {"_id": schema["_id"]},
                    {"$rename": {"schema_version": "version"}}
                )
            
            async for doc in db.schema_versions.find({}):
                await db.schema_versions.update_one(
                    {"_id": doc["_id"]},
                    {"$rename": {"schema_version": "version"}}
                )
            
            return True
        except Exception as e:
            logger.error(f"Schema version rename migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class RemoveSchemaNameField(Migration):
    def __init__(self):
        super().__init__(description="Remove schema_name field from prompts collection")
        
    async def up(self, db) -> bool:
        """Remove schema_name field from prompts collection"""
        try:
            # Remove schema_name field from all documents in prompts collection
            result = await db.prompts.update_many(
                {"schema_name": {"$exists": True}},
                {"$unset": {"schema_name": ""}}
            )
            
            logger.info(f"Removed schema_name field from {result.modified_count} documents")
            return True
            
        except Exception as e:
            logger.error(f"Remove schema_name field migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Restore schema_name field using schema_id to look up schemas"""
        try:
            # For each prompt with schema_id, look up the schema and add its name
            cursor = db.prompts.find({"schema_id": {"$exists": True, "$ne": None}})
            
            restored_count = 0
            async for prompt in cursor:
                if "schema_id" in prompt and prompt["schema_id"]:
                    # Find the corresponding schema
                    schema = await db.schemas.find_one({
                        "schema_id": prompt["schema_id"],
                        "schema_version": prompt.get("schema_version", 1)
                    })
                    
                    if schema and "name" in schema:
                        # Update the prompt with the schema name
                        await db.prompts.update_one(
                            {"_id": prompt["_id"]},
                            {"$set": {"schema_name": schema["name"]}}
                        )
                        restored_count += 1
            
            logger.info(f"Restored schema_name field for {restored_count} documents")
            return True
            
        except Exception as e:
            logger.error(f"Restore schema_name field migration failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class RenameCollections(Migration):
    def __init__(self):
        super().__init__(description="Rename schema and prompt collections to match new architecture")
        
    async def up(self, db) -> bool:
        """Rename collections: 
           schemas → schema_revisions
           schema_versions → schemas
           prompts → prompt_revisions
           prompt_versions → prompts
        """
        try:
            # Create new collections with data from old ones
            # 1. Copy schemas to schema_revisions
            schemas_cursor = db.schemas.find({})
            async for doc in schemas_cursor:
                await db.schema_revisions.insert_one(doc)
            
            # 2. Drop the schemas collection
            await db.schemas.drop()
            
            # 3. Copy schema_versions to schemas
            schema_versions_cursor = db.schema_versions.find({})
            async for doc in schema_versions_cursor:
                await db.schemas.insert_one(doc)
            
            # 4. Drop the schema_versions collection
            await db.schema_versions.drop()
            
            # 5. Copy prompts to prompt_revisions
            prompts_cursor = db.prompts.find({})
            async for doc in prompts_cursor:
                await db.prompt_revisions.insert_one(doc)
            
            # 6. Drop the prompts collection
            await db.prompts.drop()
            
            # 7. Copy prompt_versions to prompts
            prompt_versions_cursor = db.prompt_versions.find({})
            async for doc in prompt_versions_cursor:
                await db.prompts.insert_one(doc)
            
            # 8. Drop the prompt_versions collection
            await db.prompt_versions.drop()

            # 9. In the prompts collection, rename the version field to prompt_version
            await db.prompts.update_many(
                {},
                {"$rename": {"version": "prompt_version"}}
            )
            
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Revert collection renaming:
           schema_revisions → schemas
           schemas → schema_versions
           prompt_revisions → prompts
           prompts → prompt_versions
        """
        try:
            # Create old collections with data from new ones
            # 1. Copy schema_revisions to schemas
            schema_revisions_cursor = db.schema_revisions.find({})
            async for doc in schema_revisions_cursor:
                await db.schemas.insert_one(doc)
            
            # 2. Copy schemas to schema_versions
            schemas_cursor = db.schemas.find({})
            async for doc in schemas_cursor:
                await db.schema_versions.insert_one(doc)
            
            # 3. Copy prompt_revisions to prompts
            prompt_revisions_cursor = db.prompt_revisions.find({})
            async for doc in prompt_revisions_cursor:
                await db.prompts.insert_one(doc)
            
            # 4. Copy prompts to prompt_versions
            prompts_cursor = db.prompts.find({})
            async for doc in prompts_cursor:
                await db.prompt_versions.insert_one(doc)
            
            # Drop new collections (in reverse order to avoid conflicts)
            await db.prompts.drop()
            await db.prompt_revisions.drop()
            await db.schemas.drop()
            await db.schema_revisions.drop()
            
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class UseMongoObjectIDs(Migration):
    def __init__(self):
        super().__init__(description="Convert schema and prompt IDs to MongoDB ObjectIDs")
        
    async def up(self, db) -> bool:
        """
        Convert schema and prompt IDs to MongoDB ObjectIDs and update references in revisions.
        """
        try:
            from bson import ObjectId
            
            # Process schemas first
            schema_mapping = {}  # old_id -> new_objectid
            
            # Get all existing schemas
            schemas_cursor = db.schemas.find({})
            schema_docs = []
            async for schema in schemas_cursor:
                schema_docs.append(schema)
            
            # For each schema, create a new document with ObjectId
            for old_schema in schema_docs:
                old_id = old_schema["_id"]
                
                # Create a new document with a new ObjectId
                new_schema = old_schema.copy()
                del new_schema["_id"]  # Remove _id to let MongoDB generate a new one
                
                result = await db.schemas.insert_one(new_schema)
                new_id = result.inserted_id
                
                # Store mapping
                schema_mapping[old_id] = new_id
                
                # Delete old document
                await db.schemas.delete_one({"_id": old_id})
                
                logger.info(f"Converted schema ID: {old_id} -> {new_id}")
            
            # Update schema_revisions to reference new schema IDs
            revisions_cursor = db.schema_revisions.find({"schema_id": {"$exists": True}})
            async for revision in revisions_cursor:
                old_id = revision.get("schema_id")
                if old_id in schema_mapping:
                    new_id = schema_mapping[old_id]
                    await db.schema_revisions.update_one(
                        {"_id": revision["_id"]},
                        {"$set": {"schema_id": str(new_id)}}
                    )
            
            # Process prompts
            prompt_mapping = {}  # old_id -> new_objectid
            
            # Get all existing prompts
            prompts_cursor = db.prompts.find({})
            prompt_docs = []
            async for prompt in prompts_cursor:
                prompt_docs.append(prompt)
            
            # For each prompt, create a new document with ObjectId
            for old_prompt in prompt_docs:
                old_id = old_prompt["_id"]
                
                # Create a new document with a new ObjectId
                new_prompt = old_prompt.copy()
                del new_prompt["_id"]  # Remove _id to let MongoDB generate a new one
                
                # Update schema_id reference if it exists
                if "schema_id" in new_prompt and new_prompt["schema_id"] in schema_mapping:
                    new_prompt["schema_id"] = str(schema_mapping[new_prompt["schema_id"]])
                
                result = await db.prompts.insert_one(new_prompt)
                new_id = result.inserted_id
                
                # Store mapping
                prompt_mapping[old_id] = new_id
                
                # Delete old document
                await db.prompts.delete_one({"_id": old_id})
                
                logger.info(f"Converted prompt ID: {old_id} -> {new_id}")
            
            # Update prompt_revisions to reference new prompt IDs
            revisions_cursor = db.prompt_revisions.find({"prompt_id": {"$exists": True}})
            async for revision in revisions_cursor:
                old_id = revision.get("prompt_id")
                if old_id in prompt_mapping:
                    new_id = prompt_mapping[old_id]
                    await db.prompt_revisions.update_one(
                        {"_id": revision["_id"]},
                        {"$set": {"prompt_id": str(new_id)}}
                    )
                
                # Also update schema_id if it exists
                if "schema_id" in revision and revision["schema_id"] in schema_mapping:
                    new_schema_id = schema_mapping[revision["schema_id"]]
                    await db.prompt_revisions.update_one(
                        {"_id": revision["_id"]},
                        {"$set": {"schema_id": str(new_schema_id)}}
                    )
            
            return True
            
        except Exception as e:
            logger.error(f"Migration to MongoDB ObjectIDs failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """
        It's not practical to revert this migration as the original IDs are lost.
        This is a one-way migration.
        """
        logger.warning("Cannot revert migration to MongoDB ObjectIDs as original IDs are not preserved.")
        return False

# Add this new migration class before the MIGRATIONS list
class MigratePromptNames(Migration):
    def __init__(self):
        super().__init__(description="Copy prompt names from prompt_revisions to prompts")
        
    async def up(self, db) -> bool:
        """Copy prompt names from prompt_revisions to prompts, then delete the names from prompt_revisions"""
        try:
            # Get all prompts
            prompts_cursor = db.prompts.find({})
            
            updated_count = 0
            skipped_count = 0
            
            async for prompt in prompts_cursor:
                prompt_id = prompt.get("_id")
                prompt_version = prompt.get("prompt_version", 1)
                
                # Skip if prompt already has a name
                if "name" in prompt and prompt["name"]:
                    skipped_count += 1
                    continue
                
                # Find corresponding prompt_revision
                revision = await db.prompt_revisions.find_one({
                    "prompt_id": str(prompt_id),
                    "prompt_version": prompt_version
                })
                
                if revision and "name" in revision:
                    # Copy name to the prompt
                    await db.prompts.update_one(
                        {"_id": prompt_id},
                        {"$set": {"name": revision["name"]}}
                    )
                    updated_count += 1
            
            logger.info(f"Updated {updated_count} prompts with names, skipped {skipped_count} prompts")
            
            # Remove name field from all prompt_revisions
            result = await db.prompt_revisions.update_many(
                {"name": {"$exists": True}},
                {"$unset": {"name": ""}}
            )
            
            logger.info(f"Removed name field from {result.modified_count} prompt_revisions")
            
            return True
            
        except Exception as e:
            logger.error(f"Prompt name migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Restore prompt names from prompts to prompt_revisions"""
        try:
            # For each prompt, copy its name back to all matching prompt_revisions
            prompts_cursor = db.prompts.find({"name": {"$exists": True}})
            
            restored_count = 0
            async for prompt in prompts_cursor:
                prompt_id = prompt.get("_id")
                name = prompt.get("name")
                
                if name:
                    # Find all revisions for this prompt
                    result = await db.prompt_revisions.update_many(
                        {"prompt_id": str(prompt_id)},
                        {"$set": {"name": name}}
                    )
                    
                    restored_count += result.modified_count
            
            logger.info(f"Restored name field for {restored_count} prompt_revisions")
            return True
            
        except Exception as e:
            logger.error(f"Prompt name migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class MigratePromptOrganizationIDs(Migration):
    def __init__(self):
        super().__init__(description="Copy organization_id from prompt_revisions to prompts")
        
    async def up(self, db) -> bool:
        """Copy organization_id from prompt_revisions to prompts, then delete them from prompt_revisions"""
        try:
            # Get all prompts
            prompts_cursor = db.prompts.find({})
            
            updated_count = 0
            
            async for prompt in prompts_cursor:
                prompt_id = prompt.get("_id")
                prompt_version = prompt.get("prompt_version", 1)
                
                # Find corresponding prompt_revision
                revision = await db.prompt_revisions.find_one({
                    "prompt_id": str(prompt_id),
                    "prompt_version": prompt_version
                })
                
                if revision:
                    update_fields = {}
                    
                    # Copy name if not already present in prompt
                    if "name" not in prompt and "name" in revision:
                        update_fields["name"] = revision["name"]
                    
                    # Copy organization_id
                    if "organization_id" in revision:
                        update_fields["organization_id"] = revision["organization_id"]
                    
                    if update_fields:
                        await db.prompts.update_one(
                            {"_id": prompt_id},
                            {"$set": update_fields}
                        )
                        updated_count += 1
            
            logger.info(f"Updated {updated_count} prompts with organization_id/name")
            
            # Remove fields from all prompt_revisions
            result = await db.prompt_revisions.update_many(
                {"$or": [
                    {"name": {"$exists": True}},
                    {"organization_id": {"$exists": True}}
                ]},
                {"$unset": {
                    "name": "",
                    "organization_id": ""
                }}
            )
            
            logger.info(f"Removed fields from {result.modified_count} prompt_revisions")
            
            return True
            
        except Exception as e:
            logger.error(f"Organization ID migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Restore organization_id and name from prompts to prompt_revisions"""
        try:
            # For each prompt, copy its organization_id back to all matching prompt_revisions
            prompts_cursor = db.prompts.find({
                "$or": [
                    {"name": {"$exists": True}},
                    {"organization_id": {"$exists": True}}
                ]
            })
            
            restored_count = 0
            async for prompt in prompts_cursor:
                prompt_id = prompt.get("_id")
                update_fields = {}
                
                if "name" in prompt:
                    update_fields["name"] = prompt["name"]
                
                if "organization_id" in prompt:
                    update_fields["organization_id"] = prompt["organization_id"]
                
                if update_fields:
                    # Find all revisions for this prompt
                    result = await db.prompt_revisions.update_many(
                        {"prompt_id": str(prompt_id)},
                        {"$set": update_fields}
                    )
                    
                    restored_count += result.modified_count
            
            logger.info(f"Restored fields for {restored_count} prompt_revisions")
            return True
            
        except Exception as e:
            logger.error(f"Organization ID migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class MigrateSchemaOrganizationIDs(Migration):
    def __init__(self):
        super().__init__(description="Copy organization_id from schema_revisions to schemas")
        
    async def up(self, db) -> bool:
        """Copy organization_id from schema_revisions to schemas, then delete them from schema_revisions"""
        try:
            # Get all schemas
            schemas_cursor = db.schemas.find({})
            
            updated_count = 0
            
            async for schema in schemas_cursor:
                schema_id = schema.get("_id")
                schema_version = schema.get("schema_version", 1)
                
                # Find corresponding schema_revision
                revision = await db.schema_revisions.find_one({
                    "schema_id": str(schema_id),
                    "schema_version": schema_version
                })
                
                if revision:
                    update_fields = {}
                    
                    # Copy name if not already present in schema
                    if "name" not in schema and "name" in revision:
                        update_fields["name"] = revision["name"]
                    
                    # Copy organization_id
                    if "organization_id" in revision:
                        update_fields["organization_id"] = revision["organization_id"]
                    
                    if update_fields:
                        await db.schemas.update_one(
                            {"_id": schema_id},
                            {"$set": update_fields}
                        )
                        updated_count += 1
            
            logger.info(f"Updated {updated_count} schemas with organization_id/name")
            
            # Remove fields from all schema_revisions
            result = await db.schema_revisions.update_many(
                {"$or": [
                    {"name": {"$exists": True}},
                    {"organization_id": {"$exists": True}}
                ]},
                {"$unset": {
                    "name": "",
                    "organization_id": ""
                }}
            )
            
            logger.info(f"Removed fields from {result.modified_count} schema_revisions")
            
            return True
            
        except Exception as e:
            logger.error(f"Schema organization ID migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Restore organization_id and name from schemas to schema_revisions"""
        try:
            # For each schema, copy its organization_id back to all matching schema_revisions
            schemas_cursor = db.schemas.find({
                "$or": [
                    {"name": {"$exists": True}},
                    {"organization_id": {"$exists": True}}
                ]
            })
            
            restored_count = 0
            async for schema in schemas_cursor:
                schema_id = schema.get("_id")
                update_fields = {}
                
                if "name" in schema:
                    update_fields["name"] = schema["name"]
                
                if "organization_id" in schema:
                    update_fields["organization_id"] = schema["organization_id"]
                
                if update_fields:
                    # Find all revisions for this schema
                    result = await db.schema_revisions.update_many(
                        {"schema_id": str(schema_id)},
                        {"$set": update_fields}
                    )
                    
                    restored_count += result.modified_count
            
            logger.info(f"Restored fields for {restored_count} schema_revisions")
            return True
            
        except Exception as e:
            logger.error(f"Schema organization ID migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class AddPdfIdToDocuments(Migration):
    def __init__(self):
        super().__init__("Add pdf_id to documents and convert non-PDFs to PDF")

    async def up(self, db):
        analytiq_client = ad.common.get_analytiq_client()

        docs = db["docs"]
        files = db["files.files"]
        async for doc in docs.find({}):
            if "pdf_id" in doc:
                continue  # Already migrated

            file_name = doc["mongo_file_name"]
            file_ext = os.path.splitext(file_name)[1].lower()
            mime_type = ad.common.doc.EXTENSION_TO_MIME.get(file_ext)
            if mime_type == "application/pdf":
                pdf_id = doc["document_id"]
                pdf_file_name = file_name
            else:
                # Download original file
                file_blob = await ad.common.get_file_async(analytiq_client, file_name)["blob"]
                # Convert to PDF
                pdf_blob = ad.common.file.convert_to_pdf(file_blob, file_ext)
                pdf_id = ad.common.create_id()
                pdf_file_name = f"{pdf_id}.pdf"
                # Save PDF file
                await ad.common.save_file_async(analytiq_client, pdf_file_name, pdf_blob, {
                    "name": pdf_file_name,
                    "type": "application/pdf",
                    "size": len(pdf_blob),
                    "created_at": datetime.now(UTC),
                    "updated_at": datetime.now(UTC)
                })

            # Update document
            await docs.update_one(
                {"_id": doc["_id"]},
                {"$set": {"pdf_id": pdf_id, "pdf_file_name": pdf_file_name}}
            )
        return True

    async def down(self, db):
        await db["docs"].update_many({}, {"$unset": {"pdf_id": "", "pdf_file_name": ""}})
        return True

# Add this new migration class before the MIGRATIONS list
class RenamePromptIdToPromptRevId(Migration):
    def __init__(self):
        super().__init__(description="Rename prompt_id to prompt_rev_id in llm.runs collection")

    async def up(self, db) -> bool:
        try:
            # Update all documents in llm.runs collection
            result = await db["llm.runs"].update_many(
                {"prompt_id": {"$exists": True}},
                [
                    {
                        "$set": {
                            "prompt_rev_id": "$prompt_id",
                            "prompt_id": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Updated {result.modified_count} documents in llm.runs collection")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Revert the changes
            result = await db["llm.runs"].update_many(
                {"prompt_rev_id": {"$exists": True}},
                [
                    {
                        "$set": {
                            "prompt_id": "$prompt_rev_id",
                            "prompt_rev_id": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted {result.modified_count} documents in llm.runs collection")
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class RenameLlmRunsCollection(Migration):
    def __init__(self):
        super().__init__(description="Rename llm.runs collection to llm_runs")
        
    async def up(self, db) -> bool:
        """Rename llm.runs collection to llm_runs"""
        try:
            # Create new collection with data from old one
            llm_runs_cursor = db["llm.runs"].find({})
            async for doc in llm_runs_cursor:
                await db.llm_runs.insert_one(doc)
            
            # Drop the old collection
            await db["llm.runs"].drop()
            
            logger.info("Successfully renamed llm.runs collection to llm_runs")
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Revert collection renaming: llm_runs → llm.runs"""
        try:
            # Create old collection with data from new one
            llm_runs_cursor = db.llm_runs.find({})
            async for doc in llm_runs_cursor:
                await db["llm.runs"].insert_one(doc)
            
            # Drop the new collection
            await db.llm_runs.drop()
            
            logger.info("Successfully reverted llm_runs collection back to llm.runs")
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class RemoveLlmModelsAndTokens(Migration):
    def __init__(self):
        super().__init__(description="Remove llm_models and llm_tokens collections")
        
    async def up(self, db) -> bool:
        """Remove llm_models and llm_tokens collections"""
        try:
            # Drop the collections if they exist
            collections = await db.list_collection_names()
            
            if "llm_models" in collections:
                await db.llm_models.drop()
                logger.info("Dropped llm_models collection")
                
            if "llm_tokens" in collections:
                await db.llm_tokens.drop()
                logger.info("Dropped llm_tokens collection")
            
            return True
            
        except Exception as e:
            logger.error(f"Failed to remove collections: {e}")
            return False
    
    async def down(self, db) -> bool:
        """
        Cannot restore the collections as we don't have the original data.
        This is a one-way migration.
        """
        logger.warning("Cannot restore llm_models and llm_tokens collections as original data is not preserved")
        return False

# Add this new migration class before the MIGRATIONS list
class AddPromptIdAndVersionToLlmRuns(Migration):
    def __init__(self):
        super().__init__(description="Add prompt_id and prompt_version fields to llm_runs collection")
        
    async def up(self, db) -> bool:
        """Add prompt_id and prompt_version fields to all documents in llm_runs collection"""
        try:
            from bson import ObjectId
            
            # Get all documents in llm_runs that don't have prompt_id or prompt_version
            cursor = db.llm_runs.find({
                "$or": [
                    {"prompt_id": {"$exists": False}},
                    {"prompt_version": {"$exists": False}}
                ]
            })
            
            updated_count = 0
            skipped_count = 0
            error_count = 0
            
            async for doc in cursor:
                prompt_rev_id = doc.get("prompt_rev_id")
                
                if not prompt_rev_id:
                    logger.warning(f"Document {doc['_id']} missing prompt_rev_id, skipping")
                    skipped_count += 1
                    continue
                
                try:
                    # Handle special case for default prompt
                    if prompt_rev_id == "default":
                        prompt_id = "default"
                        prompt_version = 1
                    else:
                        # Look up the prompt revision
                        prompt_revision = await db.prompt_revisions.find_one({"_id": ObjectId(prompt_rev_id)})
                        if prompt_revision is None:
                            logger.warning(f"Prompt revision {prompt_rev_id} not found for document {doc['_id']}, skipping")
                            skipped_count += 1
                            continue
                        
                        prompt_id = str(prompt_revision["prompt_id"])
                        prompt_version = prompt_revision["prompt_version"]
                    
                    # Update the document
                    await db.llm_runs.update_one(
                        {"_id": doc["_id"]},
                        {
                            "$set": {
                                "prompt_id": prompt_id,
                                "prompt_version": prompt_version
                            }
                        }
                    )
                    updated_count += 1
                    
                except Exception as e:
                    logger.error(f"Error processing document {doc['_id']}: {e}")
                    error_count += 1
                    continue
            
            logger.info(f"Migration completed: {updated_count} documents updated, {skipped_count} skipped, {error_count} errors")
            return True
            
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Remove prompt_id and prompt_version fields from llm_runs collection"""
        try:
            result = await db.llm_runs.update_many(
                {
                    "$or": [
                        {"prompt_id": {"$exists": True}},
                        {"prompt_version": {"$exists": True}}
                    ]
                },
                {
                    "$unset": {
                        "prompt_id": "",
                        "prompt_version": ""
                    }
                }
            )
            
            logger.info(f"Removed prompt_id and prompt_version fields from {result.modified_count} documents")
            return True
            
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

# Add this new migration class before the MIGRATIONS list
class RenameAwsCredentialsCollection(Migration):
    def __init__(self):
        super().__init__(description="Rename aws_credentials collection to aws_config")
        
    async def up(self, db) -> bool:
        """Rename aws_credentials collection to aws_config"""
        try:
            # Check if aws_credentials collection exists
            collections = await db.list_collection_names()
            
            if "aws_credentials" in collections:
                # Create new collection with data from old one
                aws_credentials_cursor = db.aws_credentials.find({})
                async for doc in aws_credentials_cursor:
                    await db.aws_config.insert_one(doc)
                
                # Drop the old collection
                await db.aws_credentials.drop()
                
                logger.info("Successfully renamed aws_credentials collection to aws_config")
            else:
                logger.info("aws_credentials collection not found, skipping migration")
            
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Revert collection renaming: aws_config → aws_credentials"""
        try:
            # Check if aws_config collection exists
            collections = await db.list_collection_names()
            
            if "aws_config" in collections:
                # Create old collection with data from new one
                aws_config_cursor = db.aws_config.find({})
                async for doc in aws_config_cursor:
                    await db.aws_credentials.insert_one(doc)
                
                # Drop the new collection
                await db.aws_config.drop()
                
                logger.info("Successfully reverted aws_config collection back to aws_credentials")
            else:
                logger.info("aws_config collection not found, skipping revert")
            
            return True
            
        except Exception as e:
            logger.error(f"Collection rename migration revert failed: {e}")
            return False

class RenamePromptRevIdToPromptRevid(Migration):
    def __init__(self):
        super().__init__(description="Rename prompt_rev_id to prompt_revid in llm_runs collection")

    async def up(self, db) -> bool:
        try:
            # Update documents that have prompt_rev_id
            result = await db.llm_runs.update_many(
                {"prompt_rev_id": {"$exists": True}},
                [
                    {
                        "$set": {
                            "prompt_revid": "$prompt_rev_id",
                            "prompt_rev_id": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Renamed prompt_rev_id to prompt_revid in {result.modified_count} llm_runs documents")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Revert documents that have prompt_revid
            result = await db.llm_runs.update_many(
                {"prompt_revid": {"$exists": True}},
                [
                    {
                        "$set": {
                            "prompt_rev_id": "$prompt_revid",
                            "prompt_revid": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted prompt_revid to prompt_rev_id in {result.modified_count} llm_runs documents")
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False

class RenameUserFields(Migration):
    def __init__(self):
        super().__init__(description="Rename user fields to snake_case: emailVerified, hasSeenTour, createdAt, hasPassword")

    async def up(self, db) -> bool:
        try:
            # Update documents that have emailVerified, hasSeenTour, createdAt, or hasPassword
            result1 = await db.users.update_many(
                {"emailVerified": {"$exists": True}},
                [
                    {
                        "$set": {
                            "email_verified": "$emailVerified",
                            "emailVerified": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Renamed emailVerified to email_verified in {result1.modified_count} users documents")

            result2 = await db.users.update_many(
                {"hasSeenTour": {"$exists": True}},
                [
                    {
                        "$set": {
                            "has_seen_tour": "$hasSeenTour",
                            "hasSeenTour": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Renamed hasSeenTour to has_seen_tour in {result2.modified_count} users documents")

            result3 = await db.users.update_many(
                {"createdAt": {"$exists": True}},
                [
                    {
                        "$set": {
                            "created_at": "$createdAt",
                            "createdAt": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Renamed createdAt to created_at in {result3.modified_count} users documents")

            result4 = await db.users.update_many(
                {"hasPassword": {"$exists": True}},
                [
                    {
                        "$set": {
                            "has_password": "$hasPassword",
                            "hasPassword": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Renamed hasPassword to has_password in {result4.modified_count} users documents")

            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            # Revert documents that have email_verified, has_seen_tour, created_at, or has_password
            result1 = await db.users.update_many(
                {"email_verified": {"$exists": True}},
                [
                    {
                        "$set": {
                            "emailVerified": "$email_verified",
                            "email_verified": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted email_verified to emailVerified in {result1.modified_count} users documents")

            result2 = await db.users.update_many(
                {"has_seen_tour": {"$exists": True}},
                [
                    {
                        "$set": {
                            "hasSeenTour": "$has_seen_tour",
                            "has_seen_tour": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted has_seen_tour to hasSeenTour in {result2.modified_count} users documents")

            result3 = await db.users.update_many(
                {"created_at": {"$exists": True}},
                [
                    {
                        "$set": {
                            "createdAt": "$created_at",
                            "created_at": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted created_at to createdAt in {result3.modified_count} users documents")

            result4 = await db.users.update_many(
                {"has_password": {"$exists": True}},
                [
                    {
                        "$set": {
                            "hasPassword": "$has_password",
                            "has_password": "$$REMOVE"
                        }
                    }
                ]
            )
            logger.info(f"Reverted has_password to hasPassword in {result4.modified_count} users documents")

            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False


class AddOrganizationDefaultPromptEnabled(Migration):
    def __init__(self):
        super().__init__(description="Add default_prompt_enabled flag to organizations")

    async def up(self, db) -> bool:
        """
        Ensure all existing organizations have default_prompt_enabled set to True.
        This is safe to run multiple times.
        """
        try:
            result = await db.organizations.update_many(
                {"default_prompt_enabled": {"$exists": False}},
                {"$set": {"default_prompt_enabled": True}},
            )
            logger.info(
                f"Set default_prompt_enabled=True on {result.modified_count} organizations "
                f"that did not previously have the field."
            )
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        """
        Remove default_prompt_enabled from all organizations.
        """
        try:
            result = await db.organizations.update_many(
                {"default_prompt_enabled": {"$exists": True}},
                {"$unset": {"default_prompt_enabled": ""}},
            )
            logger.info(
                f"Unset default_prompt_enabled on {result.modified_count} organizations."
            )
            return True
        except Exception as e:
            logger.error(f"Migration revert failed: {e}")
            return False


class UpgradeTokens(Migration):
    def __init__(self):
        super().__init__(description="Upgrade specific encrypted fields: aws_config.access_key_id, aws_config.secret_access_key, and llm_providers.token")

    async def upgrade_encrypted_field(self, db, collection_name: str, field_name: str, doc_id_field: str = "_id", doc_name_field: str = None) -> tuple[int, int, int]:
        """Helper method to upgrade a specific encrypted field in a collection"""
        import analytiq_data as ad
        
        updated_count = 0
        skipped_count = 0
        error_count = 0
        
        # Get all documents with the encrypted field
        cursor = db[collection_name].find({field_name: {"$exists": True, "$ne": None, "$ne": ""}})
        
        async for doc in cursor:
            try:
                old_encrypted_value = doc.get(field_name)
                if not old_encrypted_value:
                    skipped_count += 1
                    continue
                
                doc_id = doc.get(doc_id_field)
                doc_name = doc.get(doc_name_field, f"doc_{doc_id}") if doc_name_field else f"doc_{doc_id}"
                
                # Try to decrypt with the fallback method
                try:
                    decrypted_value = ad.crypto.decrypt_secret(old_encrypted_value, key_env_var="FASTAPI_SECRET")
                except Exception as e:
                    logger.warning(f"Failed to decrypt {field_name} for {doc_name} with FASTAPI_SECRET: {e}")
                    # If fallback fails, try current method (value might already be upgraded)
                    try:
                        decrypted_value = ad.crypto.decrypt_secret(old_encrypted_value)
                        logger.info(f"{field_name} for {doc_name} is already using current encryption method")
                        skipped_count += 1
                        continue
                    except Exception as e2:
                        logger.error(f"Failed to decrypt {field_name} for {doc_name} with both methods: {e2}")
                        error_count += 1
                        continue
                
                # Re-encrypt with the current method
                new_encrypted_value = ad.crypto.encrypt_secret(decrypted_value)
                
                # Update the document with the new encrypted value
                await db[collection_name].update_one(
                    {doc_id_field: doc_id},
                    {"$set": {field_name: new_encrypted_value}}
                )
                
                updated_count += 1
                logger.info(f"Successfully upgraded {field_name} for {doc_name}")
                
            except Exception as e:
                logger.error(f"Error processing {field_name} for {doc_name}: {e}")
                error_count += 1
                continue
        
        return updated_count, skipped_count, error_count

    async def up(self, db) -> bool:
        """Upgrade exactly 3 specific encrypted fields by decrypting with decrypt_token_fallback() and re-encrypting with encrypt_token()"""
        try:
            total_updated = 0
            total_skipped = 0
            total_errors = 0
            
            # 1. Upgrade aws_config.access_key_id
            logger.info("Upgrading aws_config.access_key_id...")
            updated, skipped, errors = await self.upgrade_encrypted_field(
                db, "aws_config", "access_key_id", "_id", "user_id"
            )
            total_updated += updated
            total_skipped += skipped
            total_errors += errors
            logger.info(f"aws_config.access_key_id: {updated} upgraded, {skipped} skipped, {errors} errors")
            
            # 2. Upgrade aws_config.secret_access_key
            logger.info("Upgrading aws_config.secret_access_key...")
            updated, skipped, errors = await self.upgrade_encrypted_field(
                db, "aws_config", "secret_access_key", "_id", "user_id"
            )
            total_updated += updated
            total_skipped += skipped
            total_errors += errors
            logger.info(f"aws_config.secret_access_key: {updated} upgraded, {skipped} skipped, {errors} errors")
            
            # 3. Upgrade llm_providers.token
            logger.info("Upgrading llm_providers.token...")
            updated, skipped, errors = await self.upgrade_encrypted_field(
                db, "llm_providers", "token", "_id", "name"
            )
            total_updated += updated
            total_skipped += skipped
            total_errors += errors
            logger.info(f"llm_providers.token: {updated} upgraded, {skipped} skipped, {errors} errors")
            
            logger.info(f"UpgradeTokens migration completed: {total_updated} total upgraded, {total_skipped} total skipped, {total_errors} total errors")
            return True
            
        except Exception as e:
            logger.error(f"UpgradeTokens migration failed: {e}")
            return False
    
    async def down(self, db) -> bool:
        """
        Cannot revert this migration as we don't know which tokens were originally encrypted
        with the fallback method vs the current method. This is a one-way migration.
        """
        logger.warning("Cannot revert UpgradeTokens migration as original encryption method is not preserved")
        return False

class AddAccessTokenUniquenessIndex(Migration):
    def __init__(self):
        super().__init__(description="Add unique index on access_tokens.token field to ensure global token uniqueness")

    async def up(self, db) -> bool:
        """Add unique index on access_tokens.token field"""
        try:
            # Create unique index on the token field
            await db.access_tokens.create_index("token", unique=True)
            logger.info("Successfully created unique index on access_tokens.token field")
            return True
            
        except Exception as e:
            logger.error(f"Failed to create unique index on access_tokens.token: {e}")
            return False
    
    async def down(self, db) -> bool:
        """Remove unique index on access_tokens.token field"""
        try:
            # Drop the unique index
            await db.access_tokens.drop_index("token_1")
            logger.info("Successfully removed unique index on access_tokens.token field")
            return True
            
        except Exception as e:
            logger.error(f"Failed to remove unique index on access_tokens.token: {e}")
            return False


class AddWebhookDeliveriesIndexes(Migration):
    def __init__(self):
        super().__init__(description="Add indexes for webhook_deliveries (org queries and retry scanning)")

    async def up(self, db) -> bool:
        try:
            # For org-scoped delivery listing (UI)
            await db.webhook_deliveries.create_index(
                [("organization_id", 1), ("created_at", -1)],
                name="webhook_deliveries_org_created_at",
            )
            # For retry scanning / claiming due deliveries
            await db.webhook_deliveries.create_index(
                [("status", 1), ("next_attempt_at", 1)],
                name="webhook_deliveries_status_next_attempt_at",
            )
            logger.info("Successfully created webhook_deliveries indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to create webhook_deliveries indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.webhook_deliveries.drop_index("webhook_deliveries_org_created_at")
            await db.webhook_deliveries.drop_index("webhook_deliveries_status_next_attempt_at")
            logger.info("Successfully removed webhook_deliveries indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to remove webhook_deliveries indexes: {e}")
            return False


class AddWebhookEndpointsIndexes(Migration):
    def __init__(self):
        super().__init__(description="Add indexes for webhook_endpoints (org queries)")

    async def up(self, db) -> bool:
        try:
            await db.webhook_endpoints.create_index(
                [("organization_id", 1), ("created_at", 1)],
                name="webhook_endpoints_org_created_at",
            )
            return True
        except Exception as e:
            logger.error(f"Failed to create webhook_endpoints indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.webhook_endpoints.drop_index("webhook_endpoints_org_created_at")
            return True
        except Exception as e:
            logger.error(f"Failed to remove webhook_endpoints indexes: {e}")
            return False


class BackfillWebhookEndpointsFromOrganizations(Migration):
    def __init__(self):
        super().__init__(
            description="Backfill webhook_endpoints from legacy organizations.webhook config"
        )

    async def up(self, db) -> bool:
        try:
            cursor = db.organizations.find(
                {
                    "webhook": {"$exists": True, "$ne": None},
                    "webhook.url": {"$ne": None},
                }
            )
            orgs = await cursor.to_list(length=None)
            if not orgs:
                return True

            total_inserted = 0
            now = datetime.now(UTC)

            for org in orgs:
                org_oid = org["_id"]
                org_id = str(org_oid)
                existing_count = await db.webhook_endpoints.count_documents(
                    {"organization_id": org_id}
                )
                if existing_count > 0:
                    continue

                cfg = org.get("webhook") or {}
                if not cfg.get("url"):
                    continue

                doc = {
                    "organization_id": org_id,
                    "name": None,
                    "enabled": bool(cfg.get("enabled", False)),
                    "url": cfg.get("url"),
                    "events": cfg.get("events"),
                    "auth_type": cfg.get("auth_type"),
                    "auth_header_name": cfg.get("auth_header_name"),
                    "auth_header_value": cfg.get("auth_header_value"),
                    "auth_header_preview": cfg.get("auth_header_preview"),
                    "secret": cfg.get("secret"),
                    "secret_preview": cfg.get("secret_preview"),
                    "signature_enabled": cfg.get("signature_enabled"),
                    "created_at": cfg.get("created_at") or now,
                    "updated_at": cfg.get("updated_at") or now,
                }

                await db.webhook_endpoints.insert_one(doc)
                # Remove legacy embedded config now that it's been migrated to webhook_endpoints.
                await db.organizations.update_one(
                    {"_id": org_oid},
                    {"$unset": {"webhook": ""}},
                )
                total_inserted += 1

            logger.info(f"BackfillWebhookEndpointsFromOrganizations inserted {total_inserted} endpoints")
            return True
        except Exception as e:
            logger.error(f"Failed to backfill webhook_endpoints from organizations: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.webhook_endpoints.delete_many({})
            logger.info("BackfillWebhookEndpointsFromOrganizations down() removed all webhook_endpoints")
            return True
        except Exception as e:
            logger.error(f"Failed to remove webhook_endpoints during backfill down(): {e}")
            return False


class AddWebhookDeliveriesWebhookIdIndex(Migration):
    def __init__(self):
        super().__init__(
            description="Add index for webhook_deliveries by organization_id, webhook_id, created_at"
        )

    async def up(self, db) -> bool:
        try:
            await db.webhook_deliveries.create_index(
                [("organization_id", 1), ("webhook_id", 1), ("created_at", -1)],
                name="webhook_deliveries_org_webhook_created_at",
            )
            logger.info("Successfully created webhook_deliveries_org_webhook_created_at index")
            return True
        except Exception as e:
            logger.error(f"Failed to create webhook_deliveries_org_webhook_created_at index: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.webhook_deliveries.drop_index("webhook_deliveries_org_webhook_created_at")
            logger.info("Successfully removed webhook_deliveries_org_webhook_created_at index")
            return True
        except Exception as e:
            logger.error(f"Failed to remove webhook_deliveries_org_webhook_created_at index: {e}")
            return False


class AddQueueAndCollectionIndexes(Migration):
    """Add indexes for queue collections, document_index, and docs to optimize common queries."""

    def __init__(self):
        super().__init__(
            description="Add indexes for queue polling, document_index lookups, and docs listing"
        )

    async def up(self, db) -> bool:
        try:
            # 1. Queue collections: compound index on {status, created_at} for
            #    find_one_and_update({status: "pending"}, sort: {created_at: 1})
            #    Include static queues + any dynamic queues.kb_index_* collections
            queue_collections = ["queues.ocr", "queues.llm", "queues.webhook"]
            all_collections = await db.list_collection_names()
            for coll_name in all_collections:
                if coll_name.startswith("queues.kb_index_") and coll_name not in queue_collections:
                    queue_collections.append(coll_name)
            for coll_name in queue_collections:
                await db[coll_name].create_index(
                    [("status", 1), ("created_at", 1)],
                    name="status_created_at_idx",
                    background=True,
                )
            logger.info(f"Created queue indexes for {queue_collections}")

            # 2. document_index: compound unique index on {kb_id, document_id}
            #    Used by upserts, deletes, find_one lookups
            await db.document_index.create_index(
                [("kb_id", 1), ("document_id", 1)],
                unique=True,
                name="kb_id_document_id_unique_idx",
                background=True,
            )
            # Also index document_id alone for cascade-delete lookups
            await db.document_index.create_index(
                [("document_id", 1)],
                name="document_id_idx",
                background=True,
            )
            logger.info("Created document_index indexes")

            # 3. docs: compound index on {organization_id, upload_date desc}
            #    Used by paginated listing: find({organization_id: ...}).sort("upload_date", -1)
            await db.docs.create_index(
                [("organization_id", 1), ("upload_date", -1)],
                name="org_upload_date_idx",
                background=True,
            )
            logger.info("Created docs org_upload_date_idx index")

            # 4. llm_runs: compound index for fallback lookup
            #    find_one({document_id, prompt_id}, sort: {prompt_version: -1})
            await db.llm_runs.create_index(
                [("document_id", 1), ("prompt_id", 1), ("prompt_version", -1)],
                name="doc_prompt_version_idx",
                background=True,
            )
            # llm_runs: compound index for exact revision lookup
            #    find_one({document_id, prompt_revid}, sort: {_id: -1})
            await db.llm_runs.create_index(
                [("document_id", 1), ("prompt_revid", 1)],
                name="doc_prompt_revid_idx",
                background=True,
            )
            logger.info("Created llm_runs indexes")

            # 5. knowledge_bases: compound index for reconciliation polling
            #    find({reconcile_enabled: true, status: {$in: [...]}})
            await db.knowledge_bases.create_index(
                [("reconcile_enabled", 1), ("status", 1)],
                name="reconcile_status_idx",
                background=True,
            )
            logger.info("Created knowledge_bases reconcile_status_idx index")

            # 6. prompt_revisions: compound index for listing latest revision per prompt
            #    aggregate([{$match: {prompt_id: {$in: [...]}}}, {$sort: {_id: -1}}, {$group: ...}])
            await db.prompt_revisions.create_index(
                [("prompt_id", 1), ("_id", -1)],
                name="prompt_id_latest_idx",
                background=True,
            )
            logger.info("Created prompt_revisions prompt_id_latest_idx index")

            # 7. schema_revisions: compound index for listing latest revision per schema
            #    aggregate([{$match: {schema_id: {$in: [...]}}}, {$sort: {_id: -1}}, {$group: ...}])
            await db.schema_revisions.create_index(
                [("schema_id", 1), ("_id", -1)],
                name="schema_id_latest_idx",
                background=True,
            )
            logger.info("Created schema_revisions schema_id_latest_idx index")

            return True
        except Exception as e:
            logger.error(f"Failed to create indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            all_collections = await db.list_collection_names()
            queue_collections = [c for c in all_collections if c.startswith("queues.")]
            for coll_name in queue_collections:
                try:
                    await db[coll_name].drop_index("status_created_at_idx")
                except Exception:
                    pass  # Collection may not exist or index not present
            await db.document_index.drop_index("kb_id_document_id_unique_idx")
            await db.document_index.drop_index("document_id_idx")
            await db.docs.drop_index("org_upload_date_idx")
            await db.llm_runs.drop_index("doc_prompt_version_idx")
            await db.llm_runs.drop_index("doc_prompt_revid_idx")
            await db.knowledge_bases.drop_index("reconcile_status_idx")
            await db.prompt_revisions.drop_index("prompt_id_latest_idx")
            await db.schema_revisions.drop_index("schema_id_latest_idx")
            logger.info("Successfully removed all added indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to remove indexes: {e}")
            return False


class AddPromptsListIndexes(Migration):
    """Add indexes to speed up list_prompts (org prompts + document_id/tag filtering)."""

    def __init__(self):
        super().__init__(
            description="Add prompts organization_id index and prompt_revisions tag_ids index for list_prompts"
        )

    async def up(self, db) -> bool:
        try:
            # prompts: list_prompts first does find({"organization_id": organization_id})
            await db.prompts.create_index(
                [("organization_id", 1)],
                name="organization_id_idx",
                background=True,
            )
            logger.info("Created prompts organization_id_idx index")

            # prompt_revisions: when document_id is provided we $match tag_ids; multikey index supports that
            await db.prompt_revisions.create_index(
                [("prompt_id", 1), ("tag_ids", 1)],
                name="prompt_id_tag_ids_idx",
                background=True,
            )
            logger.info("Created prompt_revisions prompt_id_tag_ids_idx index")

            return True
        except Exception as e:
            logger.error(f"Failed to create prompts list indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.prompts.drop_index("organization_id_idx")
            await db.prompt_revisions.drop_index("prompt_id_tag_ids_idx")
            logger.info("Dropped prompts list indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to drop prompts list indexes: {e}")
            return False


class AddQueueVisibilityTimeoutIndexes(Migration):
    """Add indexes for queue visibility timeout pattern (reclaiming stale processing messages)."""

    def __init__(self):
        super().__init__(
            description="Add indexes for queue visibility timeout and stale message recovery"
        )

    async def up(self, db) -> bool:
        try:
            # Queue collections: compound index on {status, processing_started_at, attempts}
            # Used by recv_msg() $or query to reclaim stale processing messages:
            #   {status: "processing", processing_started_at: {$lte: cutoff}, attempts: {$lt: max}}
            queue_collections = ["queues.ocr", "queues.llm", "queues.webhook", "queues.kb_index"]
            all_collections = await db.list_collection_names()
            for coll_name in all_collections:
                if coll_name.startswith("queues.kb_index_") and coll_name not in queue_collections:
                    queue_collections.append(coll_name)

            for coll_name in queue_collections:
                await db[coll_name].create_index(
                    [("status", 1), ("processing_started_at", 1), ("attempts", 1)],
                    name="status_processing_attempts_idx",
                    background=True,
                )
            logger.info(f"Created queue visibility timeout indexes for {queue_collections}")

            return True
        except Exception as e:
            logger.error(f"Failed to create queue visibility timeout indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            queue_collections = ["queues.ocr", "queues.llm", "queues.webhook", "queues.kb_index"]
            all_collections = await db.list_collection_names()
            for coll_name in all_collections:
                if coll_name.startswith("queues.kb_index_") and coll_name not in queue_collections:
                    queue_collections.append(coll_name)

            for coll_name in queue_collections:
                try:
                    await db[coll_name].drop_index("status_processing_attempts_idx")
                except Exception:
                    pass  # Index may not exist
            logger.info("Dropped queue visibility timeout indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to drop queue visibility timeout indexes: {e}")
            return False


class FixLegacyProcessingQueueMessages(Migration):
    """Fix legacy 'processing' queue messages and clean up completed messages."""

    def __init__(self):
        super().__init__(
            description="Fix legacy processing queue messages and delete completed messages"
        )

    async def up(self, db) -> bool:
        try:
            # Get all queue collections
            queue_collections = ["queues.ocr", "queues.llm", "queues.webhook", "queues.kb_index"]
            all_collections = await db.list_collection_names()
            for coll_name in all_collections:
                if coll_name.startswith("queues.kb_index_") and coll_name not in queue_collections:
                    queue_collections.append(coll_name)

            # Fix legacy "processing" messages missing required fields.
            # Set processing_started_at to epoch so they get reclaimed immediately,
            # and set attempts to 0 if missing so they can be retried.
            epoch = datetime(1970, 1, 1, tzinfo=UTC)
            total_fixed = 0
            for coll_name in queue_collections:
                result = await db[coll_name].update_many(
                    {
                        "status": "processing",
                        "processing_started_at": {"$exists": False},
                    },
                    {"$set": {"processing_started_at": epoch}},
                )
                # Also ensure attempts field exists on all processing messages
                result2 = await db[coll_name].update_many(
                    {
                        "status": "processing",
                        "attempts": {"$exists": False},
                    },
                    {"$set": {"attempts": 0}},
                )
                fixed = result.modified_count + result2.modified_count
                if fixed > 0:
                    logger.info(f"Fixed {fixed} legacy processing messages in {coll_name}")
                    total_fixed += fixed
            if total_fixed > 0:
                logger.info(f"Total legacy processing messages fixed: {total_fixed}")

            # Delete completed messages that accumulated before delete_msg was changed
            # to actually delete messages instead of marking them as completed.
            total_deleted = 0
            for coll_name in queue_collections:
                result = await db[coll_name].delete_many({"status": "completed"})
                deleted = result.deleted_count
                if deleted > 0:
                    logger.info(f"Deleted {deleted} completed messages from {coll_name}")
                    total_deleted += deleted
            if total_deleted > 0:
                logger.info(f"Total completed messages deleted: {total_deleted}")

            # Drop legacy error queue collections (ocr_err, llm_err) that are no longer used.
            # These were replaced by the dead letter pattern (move_to_dlq).
            legacy_err_queues = ["queues.ocr_err", "queues.llm_err"]
            for coll_name in legacy_err_queues:
                if coll_name in all_collections:
                    await db[coll_name].drop()
                    logger.info(f"Dropped legacy error queue collection: {coll_name}")

            return True
        except Exception as e:
            logger.error(f"Failed to fix legacy processing queue messages: {e}")
            return False

    async def down(self, db) -> bool:
        # Cannot meaningfully revert - we don't know which messages were legacy
        # and removing the fields would break the visibility timeout system
        logger.warning("Cannot revert FixLegacyProcessingQueueMessages - fields are now required")
        return True


class OcrPayloadTextractEnvelopeMigration(Migration):
    """
    GridFS OCR blobs (`ocr` bucket) historically stored a pickled flat list of Textract blocks.
    New code stores a dict with ``Blocks``, ``DocumentMetadata``, and model version fields
    (see ``run_textract``). This migration upgrades legacy list payloads in place.
    """

    def __init__(self):
        super().__init__(
            description="Wrap legacy OCR GridFS pickle lists in Textract-style dict (Blocks, DocumentMetadata)"
        )

    @staticmethod
    def _page_count_from_blocks(blocks: list) -> int:
        page_blocks = [
            b for b in blocks if isinstance(b, dict) and b.get("BlockType") == "PAGE"
        ]
        if page_blocks:
            return len(page_blocks)
        pages = [
            b.get("Page", 1)
            for b in blocks
            if isinstance(b, dict) and "Page" in b
        ]
        return max(pages) if pages else 1

    @classmethod
    def _wrap_list_blocks(cls, blocks: list) -> dict:
        return {
            "Blocks": blocks,
            "DocumentMetadata": {"Pages": cls._page_count_from_blocks(blocks)},
            "AnalyzeDocumentModelVersion": None,
            "DetectDocumentTextModelVersion": None,
        }

    @staticmethod
    def _is_reversible_envelope(obj: object) -> bool:
        """True only for payloads this migration produced (all version fields None)."""
        if not isinstance(obj, dict) or "Blocks" not in obj:
            return False
        if obj.get("AnalyzeDocumentModelVersion") is not None:
            return False
        if obj.get("DetectDocumentTextModelVersion") is not None:
            return False
        dm = obj.get("DocumentMetadata")
        if not isinstance(dm, dict) or "Pages" not in dm:
            return False
        if set(obj.keys()) - {
            "Blocks",
            "DocumentMetadata",
            "AnalyzeDocumentModelVersion",
            "DetectDocumentTextModelVersion",
        }:
            return False
        return True

    async def up(self, db) -> bool:
        try:
            fs = AsyncIOMotorGridFSBucket(db, bucket_name="ocr")
            files_coll = db["ocr.files"]

            if "ocr.files" not in await db.list_collection_names():
                logger.info("OCR migration: ocr.files bucket missing, nothing to do")
                return True

            upgraded_json = 0
            skipped_json = 0

            file_docs = await files_coll.find({"filename": {"$regex": r"_json$"}}).to_list(
                length=None
            )
            for file_doc in file_docs:
                filename = file_doc["filename"]
                try:
                    stream = await fs.open_download_stream(file_doc["_id"])
                    raw = await stream.read()
                    obj = pickle.loads(raw)
                except Exception as e:
                    logger.warning(f"OCR migration: skip unreadable {filename}: {e}")
                    skipped_json += 1
                    continue

                if isinstance(obj, dict) and "Blocks" in obj:
                    skipped_json += 1
                    continue
                if not isinstance(obj, list):
                    logger.warning(
                        f"OCR migration: skip {filename}: expected list or dict-with-Blocks, got {type(obj)}"
                    )
                    skipped_json += 1
                    continue

                new_obj = self._wrap_list_blocks(obj)
                new_bytes = pickle.dumps(new_obj)
                meta = file_doc.get("metadata") or {}
                await fs.delete(file_doc["_id"])
                await fs.upload_from_stream(filename=filename, source=new_bytes, metadata=meta)
                upgraded_json += 1
                logger.info(f"OCR migration: upgraded {filename} to Textract envelope")
                # Same document may still have a legacy *_list blob (e.g. duplicate row); remove it
                # so GridFS does not keep an orphan that confuses rollback / storage accounting.
                if filename.endswith("_json"):
                    base = filename[: -len("_json")]
                    list_doc = await files_coll.find_one({"filename": f"{base}_list"})
                    if list_doc:
                        await fs.delete(list_doc["_id"])
                        logger.info(
                            f"OCR migration: removed legacy {base}_list after upgrading {filename}"
                        )

            legacy_list_docs = await files_coll.find({"filename": {"$regex": r"_list$"}}).to_list(
                length=None
            )
            upgraded_list = 0
            for file_doc in legacy_list_docs:
                filename = file_doc["filename"]
                if not filename.endswith("_list"):
                    continue
                base = filename[: -len("_list")]
                json_filename = f"{base}_json"
                has_json = await files_coll.find_one({"filename": json_filename})
                if has_json:
                    await fs.delete(file_doc["_id"])
                    logger.info(f"OCR migration: removed orphan {filename} ( {json_filename} exists)")
                    continue
                try:
                    stream = await fs.open_download_stream(file_doc["_id"])
                    raw = await stream.read()
                    obj = pickle.loads(raw)
                except Exception as e:
                    logger.warning(f"OCR migration: skip unreadable {filename}: {e}")
                    continue
                if not isinstance(obj, list):
                    logger.warning(
                        f"OCR migration: skip {filename}: expected list in legacy _list file, got {type(obj)}"
                    )
                    continue
                new_obj = self._wrap_list_blocks(obj)
                new_bytes = pickle.dumps(new_obj)
                meta = file_doc.get("metadata") or {}
                list_gridfs_id = file_doc["_id"]
                # Store _json first, then remove _list so we never leave only a deleted source if upload fails
                await fs.upload_from_stream(filename=json_filename, source=new_bytes, metadata=meta)
                await fs.delete(list_gridfs_id)
                upgraded_list += 1
                logger.info(
                    f"OCR migration: migrated {filename} -> {json_filename} (Textract envelope); removed legacy _list"
                )

            logger.info(
                f"OCR migration: _json upgraded={upgraded_json} skipped={skipped_json}; _list migrated={upgraded_list}"
            )
            return True
        except Exception as e:
            logger.error(f"OCR payload migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            fs = AsyncIOMotorGridFSBucket(db, bucket_name="ocr")
            files_coll = db["ocr.files"]

            if "ocr.files" not in await db.list_collection_names():
                return True

            reverted = 0
            skipped = 0
            file_docs = await files_coll.find({"filename": {"$regex": r"_json$"}}).to_list(
                length=None
            )
            for file_doc in file_docs:
                filename = file_doc["filename"]
                try:
                    stream = await fs.open_download_stream(file_doc["_id"])
                    raw = await stream.read()
                    obj = pickle.loads(raw)
                except Exception as e:
                    logger.warning(f"OCR migration down: skip unreadable {filename}: {e}")
                    skipped += 1
                    continue
                if not self._is_reversible_envelope(obj):
                    skipped += 1
                    continue
                blocks = obj["Blocks"]
                new_bytes = pickle.dumps(blocks)
                meta = file_doc.get("metadata") or {}
                await fs.delete(file_doc["_id"])
                await fs.upload_from_stream(filename=filename, source=new_bytes, metadata=meta)
                reverted += 1
                logger.info(f"OCR migration down: reverted {filename} to flat block list")

            logger.info(f"OCR migration down: reverted={reverted} skipped={skipped}")
            return True
        except Exception as e:
            logger.error(f"OCR payload migration revert failed: {e}")
            return False


class AddKbLexicalSearchIndexes(Migration):
    """Add Atlas Search lexical index (chunk_text) on existing KB vector collections for hybrid retrieval."""

    def __init__(self):
        super().__init__(
            description="Add kb_lexical_index Atlas Search index on each kb_vectors_* collection"
        )

    async def up(self, db) -> bool:
        try:
            lexical_def = kb_lexical_search_index_definition()
            kbs = await db.knowledge_bases.find({}, projection={"_id": 1}).to_list(length=None)
            collections = set(await db.list_collection_names())
            for kb in kbs:
                kb_id = str(kb["_id"])
                coll_name = f"kb_vectors_{kb_id}"
                if coll_name not in collections:
                    continue
                try:
                    await db.command({
                        "createSearchIndexes": coll_name,
                        "indexes": [lexical_def],
                    })
                    logger.info(
                        f"Created lexical search index kb_lexical_index on {coll_name}"
                    )
                except Exception as e:
                    err = str(e).lower()
                    if (
                        "already exists" in err
                        or "duplicate" in err
                        or "index already exists" in err
                    ):
                        logger.info(
                            f"Lexical search index already present on {coll_name}: {str(e)[:200]}"
                        )
                        continue
                    logger.error(
                        f"Failed to create lexical search index on {coll_name}: {e}"
                    )
                    return False
            return True
        except Exception as e:
            logger.error(f"AddKbLexicalSearchIndexes failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            kbs = await db.knowledge_bases.find({}, projection={"_id": 1}).to_list(length=None)
            collections = set(await db.list_collection_names())
            for kb in kbs:
                kb_id = str(kb["_id"])
                coll_name = f"kb_vectors_{kb_id}"
                if coll_name not in collections:
                    continue
                try:
                    await db.command({
                        "dropSearchIndex": coll_name,
                        "name": "kb_lexical_index",
                    })
                    logger.info(f"Dropped lexical search index on {coll_name}")
                except Exception as e:
                    logger.warning(
                        f"Could not drop lexical search index on {coll_name}: {e}"
                    )
            return True
        except Exception as e:
            logger.error(f"AddKbLexicalSearchIndexes down failed: {e}")
            return False


class FixKbLexicalSearchIndexFilterFields(Migration):
    """Re-map lexical index filter fields as token so ``equals`` / ``in`` match stored string ids."""

    def __init__(self):
        super().__init__(
            description=(
                "Fix kb_lexical_index organization_id and metadata_snapshot.tag_ids mappings "
                "for Atlas Search compound filters"
            )
        )

    async def _apply_lexical_definition(self, db, coll_name: str, definition: dict) -> bool:
        try:
            await db.command({
                "updateSearchIndex": coll_name,
                "name": "kb_lexical_index",
                "definition": definition,
            })
            logger.info(f"Updated kb_lexical_index mappings on {coll_name}")
            return True
        except Exception as e:
            logger.warning(
                f"updateSearchIndex failed on {coll_name} ({str(e)[:200]}), recreating index"
            )
            try:
                await db.command({
                    "dropSearchIndex": coll_name,
                    "name": "kb_lexical_index",
                })
            except Exception as drop_err:
                logger.warning(f"dropSearchIndex on {coll_name}: {drop_err}")
            try:
                await db.command({
                    "createSearchIndexes": coll_name,
                    "indexes": [{
                        "name": "kb_lexical_index",
                        "type": "search",
                        "definition": definition,
                    }],
                })
                logger.info(f"Recreated kb_lexical_index on {coll_name}")
                return True
            except Exception as create_err:
                logger.error(f"Failed to recreate kb_lexical_index on {coll_name}: {create_err}")
                return False

    async def up(self, db) -> bool:
        try:
            definition = kb_lexical_search_index_definition()["definition"]
            kbs = await db.knowledge_bases.find({}, projection={"_id": 1}).to_list(length=None)
            collections = set(await db.list_collection_names())
            for kb in kbs:
                coll_name = f"kb_vectors_{str(kb['_id'])}"
                if coll_name not in collections:
                    continue
                if not await self._apply_lexical_definition(db, coll_name, definition):
                    return False
            return True
        except Exception as e:
            logger.error(f"FixKbLexicalSearchIndexFilterFields failed: {e}")
            return False

    async def down(self, db) -> bool:
        legacy_definition = {
            "mappings": {
                "dynamic": False,
                "fields": {
                    "chunk_text": {"type": "string"},
                    "heading_path": {"type": "string"},
                    "organization_id": {"type": "string"},
                    "metadata_snapshot": {
                        "type": "document",
                        "fields": {
                            "tag_ids": {"type": "objectId"},
                            "upload_date": {"type": "date"},
                        },
                    },
                }
            }
        }
        try:
            kbs = await db.knowledge_bases.find({}, projection={"_id": 1}).to_list(length=None)
            collections = set(await db.list_collection_names())
            for kb in kbs:
                coll_name = f"kb_vectors_{str(kb['_id'])}"
                if coll_name not in collections:
                    continue
                if not await self._apply_lexical_definition(db, coll_name, legacy_definition):
                    return False
            return True
        except Exception as e:
            logger.error(f"FixKbLexicalSearchIndexFilterFields down failed: {e}")
            return False


class EnsureKbSearchIndexes(Migration):
    """Create missing kb_vector_index / kb_lexical_index after restore or mongot catalog loss."""

    def __init__(self):
        super().__init__(
            description=(
                "Ensure kb_vector_index and kb_lexical_index exist on each kb_vectors_* collection"
            )
        )

    async def up(self, db) -> bool:
        try:
            summary = await ensure_all_kb_search_indexes(db)
            logger.info(f"EnsureKbSearchIndexes summary: {summary}")
            return True
        except Exception as e:
            logger.error(f"EnsureKbSearchIndexes failed: {e}")
            return False

    async def down(self, db) -> bool:
        # Do not drop search indexes on revert (data plane safety).
        return True


class AddAgentThreadsIndexes(Migration):
    def __init__(self):
        super().__init__(
            description="Add compound indexes on agent_threads for document and KB thread list queries"
        )

    async def up(self, db) -> bool:
        try:
            # For document-agent thread listing: GET .../documents/{id}/chat/threads
            await db.agent_threads.create_index(
                [("organization_id", 1), ("document_id", 1), ("created_by", 1), ("updated_at", -1)],
                name="agent_threads_doc_list_idx",
                background=True,
            )
            # For KB chat thread listing: GET .../knowledge-bases/{kb_id}/chat/threads
            await db.agent_threads.create_index(
                [("organization_id", 1), ("kb_id", 1), ("created_by", 1), ("updated_at", -1)],
                name="agent_threads_kb_list_idx",
                background=True,
            )
            logger.info("Created agent_threads list indexes")
            return True
        except Exception as e:
            logger.error(f"AddAgentThreadsIndexes up failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.agent_threads.drop_index("agent_threads_doc_list_idx")
            await db.agent_threads.drop_index("agent_threads_kb_list_idx")
            logger.info("Dropped agent_threads list indexes")
            return True
        except Exception as e:
            logger.error(f"AddAgentThreadsIndexes down failed: {e}")
            return False


class RenameAgentThreadsToChatThreads(Migration):
    """
    agent_threads → chat_threads (same pattern as RenameAwsCredentialsCollection / RenameLlmRunsCollection:
    copy documents, drop old collection). Recreate list indexes on chat_threads (copy does not move indexes).
    Then unset model and trim messages to 25.
    """

    def __init__(self):
        super().__init__(
            description="Rename agent_threads to chat_threads, remove model field, trim messages to 25"
        )

    async def _copy_collection(self, db, src: str, dst: str) -> None:
        cursor = db[src].find({})
        async for doc in cursor:
            await db[dst].insert_one(doc)

    async def _create_chat_threads_list_indexes(self, db) -> None:
        await db.chat_threads.create_index(
            [("organization_id", 1), ("document_id", 1), ("created_by", 1), ("updated_at", -1)],
            name="chat_threads_doc_list_idx",
            background=True,
        )
        await db.chat_threads.create_index(
            [("organization_id", 1), ("kb_id", 1), ("created_by", 1), ("updated_at", -1)],
            name="chat_threads_kb_list_idx",
            background=True,
        )

    async def _create_agent_threads_list_indexes(self, db) -> None:
        await db.agent_threads.create_index(
            [("organization_id", 1), ("document_id", 1), ("created_by", 1), ("updated_at", -1)],
            name="agent_threads_doc_list_idx",
            background=True,
        )
        await db.agent_threads.create_index(
            [("organization_id", 1), ("kb_id", 1), ("created_by", 1), ("updated_at", -1)],
            name="agent_threads_kb_list_idx",
            background=True,
        )

    async def up(self, db) -> bool:
        try:
            names = await db.list_collection_names()
            if "agent_threads" in names:
                if "chat_threads" in names:
                    logger.warning(
                        "RenameAgentThreadsToChatThreads: both agent_threads and chat_threads exist; "
                        "skipping copy (run manual cleanup if needed)"
                    )
                else:
                    await self._copy_collection(db, "agent_threads", "chat_threads")
                    await db["agent_threads"].drop()
                    await self._create_chat_threads_list_indexes(db)
                    logger.info("Moved agent_threads → chat_threads (copy + drop), recreated list indexes")

            names = await db.list_collection_names()
            if "chat_threads" not in names:
                logger.info("RenameAgentThreadsToChatThreads: no chat_threads collection, done")
                return True

            coll = db["chat_threads"]
            await coll.update_many({}, {"$unset": {"model": ""}})
            await coll.update_many(
                {},
                [
                    {
                        "$set": {
                            "messages": {
                                "$cond": [
                                    {"$gt": [{"$size": {"$ifNull": ["$messages", []]}}, 25]},
                                    {"$slice": [{"$ifNull": ["$messages", []]}, -25]},
                                    {"$ifNull": ["$messages", []]},
                                ]
                            }
                        }
                    }
                ],
            )
            logger.info("RenameAgentThreadsToChatThreads: unset model and trimmed long message arrays")
            return True
        except Exception as e:
            logger.error(f"RenameAgentThreadsToChatThreads up failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            names = await db.list_collection_names()
            if "chat_threads" in names and "agent_threads" not in names:
                await self._copy_collection(db, "chat_threads", "agent_threads")
                await db["chat_threads"].drop()
                await self._create_agent_threads_list_indexes(db)
                logger.info("Reverted: chat_threads → agent_threads (copy + drop), recreated list indexes")
            return True
        except Exception as e:
            logger.error(f"RenameAgentThreadsToChatThreads down failed: {e}")
            return False


# List of all migrations in order
class MigrateAwsAndVertexToCloudConfig(Migration):
    def __init__(self):
        super().__init__(
            description="Migrate aws_config and Vertex llm_providers token into cloud_config (type aws / gcp)"
        )

    async def up(self, db) -> bool:
        try:
            names = await db.list_collection_names()

            # 1) aws_config -> cloud_config (type aws)
            aws_count = await db.cloud_config.count_documents({"type": "aws"})
            if aws_count == 0 and "aws_config" in names:
                cursor = db.aws_config.find({})
                async for doc in cursor:
                    new_doc = {k: v for k, v in doc.items() if k != "_id"}
                    new_doc["type"] = "aws"
                    await db.cloud_config.insert_one(new_doc)
                logger.info("Migrated aws_config documents to cloud_config (type aws)")

            # 2) Vertex token -> cloud_config (type gcp), then remove legacy key from llm_providers
            vertex = await db.llm_providers.find_one({"litellm_provider": "vertex_ai"})
            if vertex and vertex.get("token"):
                existing_gcp = await db.cloud_config.find_one({"type": "gcp"})
                if not existing_gcp:
                    aws_cloud = await db.cloud_config.find_one({"type": "aws"})
                    user_id = aws_cloud.get("user_id") if aws_cloud else None
                    if not user_id:
                        admin_email = os.getenv("ADMIN_EMAIL")
                        if admin_email:
                            admin_u = await db.users.find_one({"email": admin_email})
                            if admin_u:
                                user_id = str(admin_u["_id"])
                    await db.cloud_config.insert_one(
                        {
                            "type": "gcp",
                            "user_id": user_id,
                            "service_account_json": vertex["token"],
                            "created_at": vertex.get("token_created_at"),
                        }
                    )
                    logger.info("Migrated vertex_ai token to cloud_config (type gcp)")

            # 3) Drop legacy aws_config collection (data now lives under cloud_config type aws)
            names = await db.list_collection_names()
            if "aws_config" in names:
                await db.drop_collection("aws_config")
                logger.info("Dropped legacy aws_config collection")

            # 4) Remove legacy Vertex secret fields from llm_providers once stored in cloud_config
            if await db.cloud_config.find_one({"type": "gcp"}):
                await db.llm_providers.update_one(
                    {"litellm_provider": "vertex_ai"},
                    {"$unset": {"token": 1, "token_created_at": 1}},
                )
                logger.info("Removed legacy vertex_ai token fields from llm_providers")

            return True
        except Exception as e:
            logger.error(f"MigrateAwsAndVertexToCloudConfig failed: {e}")
            return False

    async def down(self, db) -> bool:
        """
        Restore aws_config and llm_providers.vertex_ai.token from cloud_config, then drop cloud_config.
        """
        try:
            names = await db.list_collection_names()
            if "cloud_config" not in names:
                logger.info("MigrateAwsAndVertexToCloudConfig down: cloud_config missing, nothing to do")
                return True

            # 1) Recreate aws_config from cloud_config documents with type aws (strip discriminator)
            cursor = db.cloud_config.find({"type": "aws"})
            aws_docs = await cursor.to_list(length=None)
            for doc in aws_docs:
                new_doc = {k: v for k, v in doc.items() if k not in ("_id", "type")}
                await db.aws_config.insert_one(new_doc)
            if aws_docs:
                logger.info(
                    f"MigrateAwsAndVertexToCloudConfig down: restored {len(aws_docs)} document(s) to aws_config"
                )

            # 2) Restore Vertex secret on llm_providers from the first type gcp document
            gcp = await db.cloud_config.find_one({"type": "gcp"})
            if gcp and gcp.get("service_account_json"):
                await db.llm_providers.update_one(
                    {"litellm_provider": "vertex_ai"},
                    {
                        "$set": {
                            "token": gcp["service_account_json"],
                            "token_created_at": gcp.get("created_at"),
                        }
                    },
                )
                logger.info("MigrateAwsAndVertexToCloudConfig down: restored vertex_ai token from cloud_config gcp")

            await db.drop_collection("cloud_config")
            logger.info("MigrateAwsAndVertexToCloudConfig down: dropped cloud_config collection")
            return True
        except Exception as e:
            logger.error(f"MigrateAwsAndVertexToCloudConfig down failed: {e}")
            return False


class AddGridFSFilesBucketIndexes(Migration):
    """
    Standard GridFS indexes for document blobs (``files``) and OCR payloads (``ocr``).

    Collections: ``{bucket}.files`` and ``{bucket}.chunks`` for each bucket.
    Motor/PyMongo normally creates these on first upload; DBs restored without them only have
    ``_id``. Without ``{files_id, n}`` on chunks, chunk reads can scan the whole collection.
    """

    CHUNKS_INDEX = "files_id_1_n_1"
    FILES_INDEX = "filename_1_uploadDate_1"
    BUCKETS = ("files", "ocr")

    def __init__(self):
        super().__init__(
            description="Add standard GridFS indexes for files and ocr buckets (*.files, *.chunks)"
        )

    async def up(self, db) -> bool:
        try:
            names = await db.list_collection_names()
            for bucket in self.BUCKETS:
                files_ns = f"{bucket}.files"
                chunks_ns = f"{bucket}.chunks"
                if files_ns in names:
                    await db[files_ns].create_index(
                        [("filename", 1), ("uploadDate", 1)],
                        name=self.FILES_INDEX,
                        background=True,
                    )
                    logger.info(f"Created GridFS index {self.FILES_INDEX} on {files_ns}")
                if chunks_ns in names:
                    await db[chunks_ns].create_index(
                        [("files_id", 1), ("n", 1)],
                        name=self.CHUNKS_INDEX,
                        unique=True,
                        background=True,
                    )
                    logger.info(
                        f"Created GridFS unique index {self.CHUNKS_INDEX} on {chunks_ns}"
                    )
            return True
        except Exception as e:
            logger.error(f"AddGridFSFilesBucketIndexes failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            names = await db.list_collection_names()
            for bucket in self.BUCKETS:
                files_ns = f"{bucket}.files"
                chunks_ns = f"{bucket}.chunks"
                if files_ns in names:
                    try:
                        await db[files_ns].drop_index(self.FILES_INDEX)
                    except Exception as ex:
                        logger.warning(f"Drop {self.FILES_INDEX} on {files_ns}: {ex}")
                if chunks_ns in names:
                    try:
                        await db[chunks_ns].drop_index(self.CHUNKS_INDEX)
                    except Exception as ex:
                        logger.warning(f"Drop {self.CHUNKS_INDEX} on {chunks_ns}: {ex}")
            logger.info("Dropped GridFS files/ocr bucket indexes (if present)")
            return True
        except Exception as e:
            logger.error(f"AddGridFSFilesBucketIndexes down failed: {e}")
            return False


class BackfillOcrTextMetadataType(Migration):
    """
    OCR text blobs (``ocr`` bucket, ``*_text`` keys) written before ``ocr_type`` was stored in
    GridFS metadata will have ``metadata.ocr_type`` missing or None. This migration sets it to
    ``"textract"`` for any such blob, since Textract was the only engine available at that time.
    """

    def __init__(self):
        super().__init__(
            description="Backfill ocr_type=textract on OCR text blobs missing the field"
        )

    async def up(self, db) -> bool:
        try:
            fs = AsyncIOMotorGridFSBucket(db, bucket_name="ocr")
            files_coll = db["ocr.files"]

            if "ocr.files" not in await db.list_collection_names():
                logger.info("BackfillOcrTextMetadataType: ocr.files missing, nothing to do")
                return True

            updated = 0
            skipped = 0
            file_docs = await files_coll.find({"filename": {"$regex": r"_text"}}).to_list(length=None)
            for file_doc in file_docs:
                meta = file_doc.get("metadata") or {}
                if meta.get("ocr_type"):
                    skipped += 1
                    continue
                meta["ocr_type"] = "textract"
                await files_coll.update_one(
                    {"_id": file_doc["_id"]},
                    {"$set": {"metadata": meta}},
                )
                updated += 1

            logger.info(
                f"BackfillOcrTextMetadataType: updated={updated} skipped={skipped}"
            )
            return True
        except Exception as e:
            logger.error(f"BackfillOcrTextMetadataType up failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            files_coll = db["ocr.files"]
            result = await files_coll.update_many(
                {"filename": {"$regex": r"_text"}, "metadata.ocr_type": "textract"},
                {"$unset": {"metadata.ocr_type": ""}},
            )
            logger.info(f"BackfillOcrTextMetadataType down: modified={result.modified_count}")
            return True
        except Exception as e:
            logger.error(f"BackfillOcrTextMetadataType down failed: {e}")
            return False


class AddCredentialsOrgNameUniqueIndex(Migration):
    def __init__(self):
        super().__init__(
            description="Unique index on credentials (organization_id, name) — one label per org"
        )

    async def up(self, db) -> bool:
        try:
            coll = db.credentials
            async for doc in coll.find({"name": {"$type": "string"}}):
                n = doc.get("name")
                if isinstance(n, str) and n != n.strip():
                    await coll.update_one({"_id": doc["_id"]}, {"$set": {"name": n.strip()}})
            await coll.create_index(
                [("organization_id", 1), ("name", 1)],
                unique=True,
                name="credentials_org_name_unique",
            )
            logger.info("Successfully created credentials_org_name_unique index")
            return True
        except Exception as e:
            logger.error(f"Failed to create credentials_org_name_unique index: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await db.credentials.drop_index("credentials_org_name_unique")
            logger.info("Dropped credentials_org_name_unique index")
            return True
        except Exception as e:
            logger.error(f"Failed to drop credentials_org_name_unique index: {e}")
            return False


class AddFlowExecutionsFlowsCredentialsListIndexes(Migration):
    """Compound indexes for org-scoped list queries (sort + pagination)."""

    def __init__(self):
        super().__init__(
            description=(
                "Indexes: flow_executions (org+started_at), (org+flow+started_at); "
                "flows (org+updated_at); credentials (org+updated_at)"
            )
        )

    async def up(self, db) -> bool:
        try:
            await db.flow_executions.create_index(
                [("organization_id", 1), ("started_at", -1)],
                name="flow_executions_org_started_at",
            )
            await db.flow_executions.create_index(
                [("organization_id", 1), ("flow_id", 1), ("started_at", -1)],
                name="flow_executions_org_flow_started_at",
            )
            await db.flows.create_index(
                [("organization_id", 1), ("updated_at", -1)],
                name="flows_org_updated_at",
            )
            await db.credentials.create_index(
                [("organization_id", 1), ("updated_at", -1)],
                name="credentials_org_updated_at",
            )
            logger.info("Successfully created flows/credentials/execution list indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to create flow list indexes: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            for coll, name in (
                (db.flow_executions, "flow_executions_org_started_at"),
                (db.flow_executions, "flow_executions_org_flow_started_at"),
                (db.flows, "flows_org_updated_at"),
                (db.credentials, "credentials_org_updated_at"),
            ):
                try:
                    await coll.drop_index(name)
                except Exception:
                    pass
            logger.info("Dropped flows/credentials/execution list indexes")
            return True
        except Exception as e:
            logger.error(f"Failed to drop flow list indexes: {e}")
            return False


class AddAccessTokenFingerprint(Migration):
    """Convert ``access_tokens`` from deterministic ciphertext lookups to
    HMAC-fingerprint lookups (see ``docs/docrouter_credentials.md`` §4).

    For each row:
      1. Decrypt the existing ``token`` field (handles both legacy fixed-IV and
         v2 random-IV ciphertexts).
      2. Compute ``fingerprint_secret`` of the plaintext.
      3. Re-encrypt the plaintext with ``encrypt_secret`` (v2 random IV) and
         store both the new ciphertext and the fingerprint.

    Rows that cannot be decrypted with the current ``NEXTAUTH_SECRET`` (e.g.
    ciphertext from before a secret rotation) or decrypt to empty plaintext are
    **deleted**. They are unusable for authentication and cannot be assigned a
    fingerprint.

    Index changes:
      - Drop the unique index on ``token`` (random-IV ciphertexts of the same
        plaintext no longer collide, so the index can't enforce uniqueness).
      - Add a unique index on ``fingerprint``.
    """

    def __init__(self):
        super().__init__(
            description=(
                "access_tokens: backfill HMAC fingerprint, re-encrypt with random IV, "
                "swap unique index from token to fingerprint"
            )
        )

    async def up(self, db) -> bool:
        try:
            import analytiq_data as ad

            # Step 1: drop legacy unique index on token (idempotent).
            try:
                await db.access_tokens.drop_index("token_1")
                logger.info("Dropped legacy access_tokens token_1 unique index")
            except Exception as e:
                logger.info(f"access_tokens token_1 index already absent: {e}")

            # Step 2: backfill fingerprint + re-encrypt for every row that
            # doesn't yet have a fingerprint. Un-decryptable or empty rows are
            # deleted — they cannot authenticate and cannot receive a fingerprint.
            updated = 0
            deleted = 0
            cursor = db.access_tokens.find(
                {"fingerprint": {"$exists": False}},
                projection={"_id": 1, "token": 1},
            )
            async for doc in cursor:
                try:
                    plaintext = ad.crypto.decrypt_secret(doc.get("token"))
                except Exception as e:
                    logger.warning(
                        f"access_tokens {doc.get('_id')}: cannot decrypt "
                        f"(likely rotated NEXTAUTH_SECRET), deleting row: {e}"
                    )
                    await db.access_tokens.delete_one({"_id": doc["_id"]})
                    deleted += 1
                    continue
                if not plaintext:
                    logger.warning(
                        f"access_tokens {doc['_id']}: empty decrypted token, deleting row"
                    )
                    await db.access_tokens.delete_one({"_id": doc["_id"]})
                    deleted += 1
                    continue
                try:
                    await db.access_tokens.update_one(
                        {"_id": doc["_id"]},
                        {
                            "$set": {
                                "token": ad.crypto.encrypt_secret(plaintext),
                                "fingerprint": ad.crypto.fingerprint_secret(plaintext),
                            }
                        },
                    )
                    updated += 1
                except Exception as e:
                    # Real failure — abort so we don't leave the collection in
                    # a half-migrated state and try again on next deploy.
                    logger.error(
                        f"access_tokens {doc.get('_id')}: write failed: {e}"
                    )
                    return False

            if deleted:
                logger.warning(
                    f"AddAccessTokenFingerprint: backfilled {updated} rows, "
                    f"deleted {deleted} unreadable or empty token row(s)"
                )
            else:
                logger.info(
                    f"AddAccessTokenFingerprint: backfilled {updated} rows"
                )

            # Step 3: unique index on fingerprint. Every surviving row has a
            # fingerprint after Step 2 (unreadable rows were deleted), so no
            # partial filter is needed.
            #
            # Drop any pre-existing index with the same name first — an earlier
            # iteration of this migration created it with a partialFilterExpression,
            # which would now conflict with the plain unique spec below.
            try:
                await db.access_tokens.drop_index("access_tokens_fingerprint_unique")
                logger.info(
                    "Dropped pre-existing access_tokens_fingerprint_unique index "
                    "to recreate with current spec"
                )
            except Exception as e:
                logger.debug(
                    f"access_tokens_fingerprint_unique not present pre-create: {e}"
                )

            await db.access_tokens.create_index(
                "fingerprint",
                unique=True,
                name="access_tokens_fingerprint_unique",
            )
            logger.info("Created access_tokens_fingerprint_unique index")

            return True
        except Exception as e:
            logger.error(f"AddAccessTokenFingerprint migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            try:
                await db.access_tokens.drop_index("access_tokens_fingerprint_unique")
            except Exception:
                pass
            await db.access_tokens.update_many({}, {"$unset": {"fingerprint": ""}})
            # We do not restore the legacy fixed-IV ciphertext or the token_1
            # index — rows re-encrypted with random IVs cannot satisfy a unique
            # index on the ciphertext, and the application no longer queries
            # by ciphertext anyway.
            return True
        except Exception as e:
            logger.error(f"AddAccessTokenFingerprint revert failed: {e}")
            return False


class RenameFlowTriggersEventTypeField(Migration):
    """Backfill ``flow_triggers.trigger_type`` from legacy ``event_type`` rows."""

    def __init__(self):
        super().__init__(
            description="flow_triggers: rename legacy event_type field to trigger_type"
        )

    async def up(self, db) -> bool:
        try:
            rows = await db.flow_triggers.find(
                {
                    "event_type": {"$exists": True, "$type": "string", "$gt": ""},
                    "$or": [
                        {"trigger_type": {"$exists": False}},
                        {"trigger_type": None},
                        {"trigger_type": ""},
                    ],
                }
            ).to_list(length=None)
            updated = 0
            for row in rows:
                event_type = row.get("event_type")
                if not isinstance(event_type, str) or not event_type.strip():
                    continue
                result = await db.flow_triggers.update_one(
                    {"_id": row["_id"]},
                    {
                        "$set": {"trigger_type": event_type.strip()},
                        "$unset": {"event_type": ""},
                    },
                )
                if result.modified_count:
                    updated += 1
            if updated:
                logger.info(
                    f"RenameFlowTriggersEventTypeField: backfilled trigger_type on {updated} rows"
                )
            return True
        except Exception as e:
            logger.error(f"RenameFlowTriggersEventTypeField migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            rows = await db.flow_triggers.find(
                {
                    "trigger_type": {"$exists": True, "$type": "string", "$gt": ""},
                    "$or": [
                        {"event_type": {"$exists": False}},
                        {"event_type": None},
                        {"event_type": ""},
                    ],
                }
            ).to_list(length=None)
            for row in rows:
                trigger_type = row.get("trigger_type")
                if not isinstance(trigger_type, str) or not trigger_type.strip():
                    continue
                await db.flow_triggers.update_one(
                    {"_id": row["_id"]},
                    {
                        "$set": {"event_type": trigger_type.strip()},
                        "$unset": {"trigger_type": ""},
                    },
                )
            return True
        except Exception as e:
            logger.error(f"RenameFlowTriggersEventTypeField revert failed: {e}")
            return False


class BackfillDocumentUpdatedAt(Migration):
    def __init__(self):
        super().__init__(description="Set docs.updated_at from upload_date or state_updated_at when missing")

    async def up(self, db) -> bool:
        docs = db["docs"]
        cursor = docs.find(
            {"updated_at": {"$exists": False}},
            projection={"upload_date": 1, "state_updated_at": 1},
        )
        updated = 0
        async for doc in cursor:
            ts = doc.get("state_updated_at") or doc.get("upload_date") or datetime.now(UTC)
            await docs.update_one({"_id": doc["_id"]}, {"$set": {"updated_at": ts}})
            updated += 1
        if updated:
            logger.info(f"BackfillDocumentUpdatedAt: set updated_at on {updated} document(s)")
        return True

    async def down(self, db) -> bool:
        return True


class UnsetLegacyMemberRoleMigration(Migration):
    def __init__(self):
        super().__init__(
            description="Remove legacy members[].role after permission_group_ids migration"
        )

    async def up(self, db) -> bool:
        from analytiq_data.team_permissions import prepare_members_for_storage

        try:
            updated = 0
            async for org in db.organizations.find({}, projection={"members": 1}):
                members = org.get("members") or []
                if not members:
                    continue
                if not any(isinstance(m, dict) and "role" in m for m in members):
                    continue
                normalized = prepare_members_for_storage(
                    [m for m in members if m.get("user_id")]
                )
                await db.organizations.update_one(
                    {"_id": org["_id"]},
                    {"$set": {"members": normalized}},
                )
                updated += 1
            if updated:
                logger.info(f"UnsetLegacyMemberRoleMigration: normalized members on {updated} org(s)")
            return True
        except Exception as e:
            logger.error(f"UnsetLegacyMemberRoleMigration failed: {e}")
            return False

    async def down(self, db) -> bool:
        return True


class MigrateCaseServerIdsMigration(Migration):
    def __init__(self):
        super().__init__(
            description="Re-key legacy case ids to 24-hex ObjectId strings; old case_id becomes name; drop display_name"
        )

    async def up(self, db) -> bool:
        from bson import ObjectId

        import analytiq_data as ad

        def legacy_dr_object_id(case_id: str) -> str | None:
            """Old auto ids were DR-{24-hex}; normalize to the same format as document ids."""
            if not case_id.startswith("DR-") or len(case_id) != 27:
                return None
            tail = case_id[3:]
            return tail if ad.common.is_valid_object_id(tail) else None

        try:
            rekeyed = 0
            renamed = 0
            id_map: dict[tuple[str, str], str] = {}

            async for row in db.cases.find({}):
                org = row.get("organization_id")
                old_id = row.get("case_id")
                if not org or not old_id:
                    continue
                if ad.common.is_valid_object_id(old_id):
                    continue
                dr_hex = legacy_dr_object_id(old_id)
                if dr_hex:
                    new_id = dr_hex
                else:
                    new_id = str(ObjectId())
                id_map[(org, old_id)] = new_id
                await db.docs.update_many(
                    {"organization_id": org, "case_id": old_id},
                    {"$set": {"case_id": new_id}},
                )
                await db.case_llm_runs.update_many(
                    {"organization_id": org, "case_id": old_id},
                    {"$set": {"case_id": new_id}},
                )
                await db.cases.update_one(
                    {"_id": row["_id"]},
                    {"$set": {"case_id": new_id, "name": old_id}},
                )
                rekeyed += 1

            async for row in db.cases.find({"display_name": {"$exists": True}}):
                op: dict = {}
                if not row.get("name"):
                    op.setdefault("$set", {})["name"] = row["display_name"]
                op.setdefault("$unset", {})["display_name"] = ""
                await db.cases.update_one({"_id": row["_id"]}, op)
                renamed += 1

            queue_coll = db.get_collection("queues.case_llm")
            queue_updated = 0
            async for msg in queue_coll.find({"msg.case_id": {"$exists": True}}):
                payload = msg.get("msg") or {}
                org = payload.get("organization_id")
                old = payload.get("case_id")
                if not org or not old:
                    continue
                new = id_map.get((org, old))
                if not new and ad.common.is_valid_object_id(old):
                    continue
                if new:
                    await queue_coll.update_one(
                        {"_id": msg["_id"]},
                        {"$set": {"msg.case_id": new}},
                    )
                    queue_updated += 1

            if rekeyed or renamed or queue_updated:
                logger.info(
                    f"MigrateCaseServerIdsMigration: rekeyed {rekeyed} cases, "
                    f"renamed display_name→name on {renamed} cases, updated {queue_updated} queue messages"
                )
            return True
        except Exception as e:
            logger.error(f"MigrateCaseServerIdsMigration failed: {e}")
            return False

    async def down(self, db) -> bool:
        return True


class OrgPermissionGroupsMigration(Migration):
    def __init__(self):
        super().__init__(
            description="Seed org permission_groups and members.permission_group_ids; set users.system_role"
        )

    async def up(self, db) -> bool:
        from analytiq_data.team_permissions import (
            BUILTIN_ADMIN,
            BUILTIN_BUILDER,
            BUILTIN_GROUP_IDS,
            BUILTIN_OPERATOR,
            builtin_permission_groups_document,
            prepare_members_for_storage,
        )

        def _group_ids_from_legacy_member(member: dict) -> list[str]:
            ids = member.get("permission_group_ids")
            if isinstance(ids, list) and ids:
                valid = [str(g) for g in ids if str(g) in BUILTIN_GROUP_IDS]
                if valid:
                    return valid
            role = member.get("role")
            if role == "admin":
                return [BUILTIN_ADMIN]
            if role == "user":
                return [BUILTIN_BUILDER]
            return [BUILTIN_OPERATOR]

        try:
            groups_doc = builtin_permission_groups_document()
            org_cursor = db.organizations.find({}, projection={"members": 1, "permission_groups": 1})
            org_updated = 0
            async for org in org_cursor:
                sets: dict = {}
                if not org.get("permission_groups"):
                    sets["permission_groups"] = groups_doc
                members = org.get("members") or []
                normalized = prepare_members_for_storage(
                    [
                        {"user_id": m["user_id"], "permission_group_ids": _group_ids_from_legacy_member(m)}
                        for m in members
                        if m.get("user_id")
                    ]
                )
                if normalized != members:
                    sets["members"] = normalized
                if sets:
                    await db.organizations.update_one({"_id": org["_id"]}, {"$set": sets})
                    org_updated += 1

            user_result = await db.users.update_many(
                {"role": "admin", "system_role": {"$exists": False}},
                {"$set": {"system_role": "sysadmin"}},
            )
            role_unset = await db.users.update_many(
                {"role": {"$exists": True}},
                {"$unset": {"role": ""}},
            )
            if org_updated or user_result.modified_count or role_unset.modified_count:
                logger.info(
                    f"OrgPermissionGroupsMigration: updated {org_updated} org(s), "
                    f"set system_role on {user_result.modified_count} user(s)"
                )
            return True
        except Exception as e:
            logger.error(f"OrgPermissionGroupsMigration failed: {e}")
            return False

    async def down(self, db) -> bool:
        return True


class RestrictAccountTokensToSysadminsMigration(Migration):
    """Account-level API tokens are for sysadmins only (Phase 0 S10): delete account tokens owned
    by anyone else, and delete tokens already past their lifetime. Not reversible (tokens are
    credentials; recreating them is not possible)."""

    def __init__(self):
        super().__init__(description="Delete non-sysadmin account tokens and expired access tokens")

    async def up(self, db) -> bool:
        try:
            sysadmin_ids = [
                str(u["_id"]) async for u in db.users.find({"system_role": "sysadmin"}, projection={"_id": 1})
            ]
            removed_account = await db.access_tokens.delete_many(
                {"organization_id": None, "user_id": {"$nin": sysadmin_ids}}
            )
            now = datetime.now(UTC)
            expired_ids = []
            async for tok in db.access_tokens.find({"lifetime": {"$gt": 0}}, projection={"created_at": 1, "lifetime": 1}):
                created = tok.get("created_at")
                if not isinstance(created, datetime):
                    continue
                if created.tzinfo is None:
                    created = created.replace(tzinfo=UTC)
                try:
                    days = int(tok.get("lifetime") or 0)
                except (TypeError, ValueError):
                    continue
                if days > 0 and created + timedelta(days=days) <= now:
                    expired_ids.append(tok["_id"])
            removed_expired = 0
            if expired_ids:
                removed_expired = (await db.access_tokens.delete_many({"_id": {"$in": expired_ids}})).deleted_count
            logger.info(
                f"RestrictAccountTokensToSysadmins: removed {removed_account.deleted_count} non-sysadmin "
                f"account tokens, {removed_expired} expired tokens"
            )
            return True
        except Exception as e:
            logger.error(f"RestrictAccountTokensToSysadmins migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        return True



class RemoveDefaultPrompt(Migration):
    """The built-in default prompt (``prompt_revid="default"``, shown as "Document Summary") was
    removed. Delete its stored results and the organizations' ``default_prompt_enabled`` flag.
    Not reversible: the deleted results cannot be recreated."""

    def __init__(self):
        super().__init__(description="Remove the default prompt: its LLM results and default_prompt_enabled")

    async def up(self, db) -> bool:
        try:
            runs = await db.llm_runs.delete_many({"prompt_revid": "default"})
            orgs = await db.organizations.update_many(
                {"default_prompt_enabled": {"$exists": True}},
                {"$unset": {"default_prompt_enabled": ""}},
            )
            logger.info(
                f"Removed the default prompt: {runs.deleted_count} LLM results deleted, "
                f"default_prompt_enabled unset on {orgs.modified_count} organizations"
            )
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        return True  # the deleted results cannot be restored


class RenameOrganizationsToTeams(Migration):
    """Organizations are teams (docs/roadmap.md item 1). Renamed in place:

    - the ``organizations`` collection to ``teams``;
    - ``organization_id`` to ``team_id`` at the top level of every collection, and in the nested
      paths of ``NESTED`` (GridFS file metadata, webhook delivery payloads, queue messages, flow
      webhook routes);
    - ``org_id`` to ``team_id`` in the collections of ``ORG_ID_COLLECTIONS``;
    - a team's ``type`` ``team`` to ``business`` (the Team plan is the Business plan);
    - the ``org.admin`` capability to ``team.admin`` in the teams' permission groups;
    - the ``organization_id`` filter field of the knowledge bases' MongoDB Search indexes.

    Indexes on the old fields are dropped first (a unique ``(organization_id, name)`` index would
    otherwise fail as the field disappears); index reconcile, which runs after the migrations,
    creates their ``team_id`` versions. Stripe metadata keeps ``org_id`` (it lives in Stripe), and
    ``stripe_events`` (copies of Stripe's events) is not changed.
    """

    ORG_ID_COLLECTIONS = (
        "payments_customers",
        "payments_usage_records",
        "payments_credit_transactions",
        "flow_results",
        "flow_triggers",
    )
    NESTED = {
        "webhook_deliveries": ("payload",),
        "flow_webhook_routes": ("production", "test"),
    }
    NOT_CHANGED = ("stripe_events",)

    def __init__(self):
        super().__init__(description="Rename organizations to teams (collection, fields, plan, capability)")

    def _nested_parents(self, name: str) -> tuple[str, ...]:
        if name.endswith(".files"):
            return ("metadata",)
        if name.startswith("queues."):
            return ("msg",)
        return self.NESTED.get(name, ())

    async def _collections(self, db) -> list[str]:
        return [
            n for n in await db.list_collection_names()
            if not n.startswith("system.") and n not in self.NOT_CHANGED
        ]

    async def _drop_indexes_on(self, db, names: list[str], fields: set[str]) -> int:
        dropped = 0
        for name in names:
            async for idx in db[name].list_indexes():
                if idx["name"] == "_id_":
                    continue
                keys = set(idx["key"].keys())
                partial = str(idx.get("partialFilterExpression", ""))
                if keys & fields or any(f in partial for f in fields):
                    await db[name].drop_index(idx["name"])
                    dropped += 1
        return dropped

    async def _rename_fields(self, db, names: list[str], old: str, new: str, org_id: str | None) -> int:
        """Rename ``old`` to ``new`` at the top level and in each collection's nested parents, and
        ``org_id`` to ``new`` in ``ORG_ID_COLLECTIONS`` (when ``org_id`` is given)."""
        changed = 0
        for name in names:
            paths = [old] + [f"{p}.{old}" for p in self._nested_parents(name)]
            if org_id and name in self.ORG_ID_COLLECTIONS:
                paths.append(org_id)
            for path in paths:
                target = path.rsplit(".", 1)[0] + "." + new if "." in path else new
                result = await db[name].update_many({path: {"$exists": True}}, {"$rename": {path: target}})
                changed += result.modified_count
        return changed

    async def _update_search_indexes(self, db, names: list[str], old: str, new: str) -> None:
        for name in names:
            if not name.startswith("kb_vectors_"):
                continue
            try:
                result = await db.command({"listSearchIndexes": name})
            except Exception as e:
                logger.info(f"Search indexes unavailable on {name}, skipped: {str(e)[:120]}")
                return
            for idx in result.get("cursor", {}).get("firstBatch", []):
                definition = idx.get("latestDefinition") or idx.get("definition")
                if not definition or old not in str(definition):
                    continue
                if "fields" in definition and isinstance(definition["fields"], list):  # vector search
                    for field in definition["fields"]:
                        if field.get("path") == old:
                            field["path"] = new
                mapping = definition.get("mappings", {}).get("fields", {})
                if old in mapping:  # lexical search
                    mapping[new] = mapping.pop(old)
                try:
                    await db.command({"updateSearchIndex": name, "name": idx["name"], "definition": definition})
                except Exception as e:
                    logger.info(f"updateSearchIndex {idx['name']} on {name} not accepted, recreating it: {str(e)[:120]}")
                    try:
                        await db.command({"dropSearchIndex": name, "name": idx["name"]})
                    except Exception as drop_err:
                        logger.warning(f"dropSearchIndex {idx['name']} on {name}: {drop_err}")
                    index = {"name": idx["name"], "definition": definition}
                    if idx.get("type"):
                        index["type"] = idx["type"]
                    await db.command({"createSearchIndexes": name, "indexes": [index]})

    async def _rename(self, db, *, to_teams: bool) -> None:
        old, new = ("organization_id", "team_id") if to_teams else ("team_id", "organization_id")
        coll_from, coll_to = ("organizations", "teams") if to_teams else ("teams", "organizations")
        names = await self._collections(db)
        nested = {f"{p}.{old}" for n in names for p in self._nested_parents(n)}
        old_fields = {old, *nested} | ({"org_id"} if to_teams else set())
        dropped = await self._drop_indexes_on(db, names, old_fields)
        changed = await self._rename_fields(db, names, old, new, "org_id" if to_teams else None)
        if not to_teams:  # down: team_id back to org_id where it was org_id
            for name in names:
                if name in self.ORG_ID_COLLECTIONS:
                    await db[name].update_many({"organization_id": {"$exists": True}},
                                               {"$rename": {"organization_id": "org_id"}})
        if coll_from in names:
            if coll_to in names and await db[coll_to].estimated_document_count():
                raise RuntimeError(f"Both {coll_from} and {coll_to} have documents; not renaming.")
            if coll_to in names:
                await db.drop_collection(coll_to)
            await db[coll_from].rename(coll_to)
        teams = db[coll_to]
        plan_old, plan_new = ("team", "business") if to_teams else ("business", "team")
        cap_old, cap_new = ("org.admin", "team.admin") if to_teams else ("team.admin", "org.admin")
        await teams.update_many({"type": plan_old}, {"$set": {"type": plan_new}})
        async for team in teams.find({"permission_groups.capabilities": cap_old}, {"permission_groups": 1}):
            groups = team.get("permission_groups") or []
            for group in groups:
                caps = group.get("capabilities")
                if isinstance(caps, list):
                    group["capabilities"] = [cap_new if c == cap_old else c for c in caps]
            await teams.update_one({"_id": team["_id"]}, {"$set": {"permission_groups": groups}})
        await self._update_search_indexes(db, names, old, new)
        logger.info(f"Renamed {coll_from} to {coll_to}: {changed} document field(s), {dropped} index(es) dropped")

    async def up(self, db) -> bool:
        try:
            await self._rename(db, to_teams=True)
            return True
        except Exception as e:
            logger.error(f"RenameOrganizationsToTeams failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            await self._rename(db, to_teams=False)
            return True
        except Exception as e:
            logger.error(f"RenameOrganizationsToTeams down failed: {e}")
            return False


class KnowledgeBasesAsSavedScopes(Migration):
    """Knowledge bases are saved scopes over one index per team (docs/knowledge_base_scope_plan.md).

    - each knowledge base keeps its name, description, system prompt and team; its ``tag_ids`` become
      its ``scope`` (``{"tag_ids": [...]}``); its per-KB settings (chunker, sizes, embedding model,
      coalesce, reconcile, status, counts) are removed;
    - a prompt version's ``kb_id`` becomes ``knowledge: {"knowledge_base_id": ...}``;
    - nothing is kept indexed (decided: the documents are indexed when a search prepares their
      scope): the ``kb_vectors_*`` collections, ``document_index``, ``embedding_cache``, the reconcile
      locks and the per-KB queues are dropped;
    - knowledge base chat threads are deleted (chat is stateless; the document agent's stay).

    ``down`` restores the knowledge bases' shape (tags, the old defaults, status ``active``) and the
    prompts' ``kb_id``; the dropped vectors are not restored (the old reconcile rebuilt them).
    """

    KB_FIELDS = (
        "tag_ids", "chunker_type", "chunk_size", "chunk_overlap", "embedding_model", "embedding_dimensions",
        "coalesce_neighbors", "reconcile_enabled", "reconcile_interval_seconds", "min_vector_score",
        "chunking_preset", "chunking_preprocess", "last_reconciled_at", "status", "document_count",
        "chunk_count", "error_message",
    )

    def __init__(self):
        super().__init__(description="Knowledge bases become saved scopes over one index per team")

    async def up(self, db) -> bool:
        try:
            async for kb in db.knowledge_bases.find({"scope": {"$exists": False}}):
                tags = [str(t) for t in (kb.get("tag_ids") or [])]
                await db.knowledge_bases.update_one(
                    {"_id": kb["_id"]},
                    {
                        "$set": {"scope": {"tag_ids": tags} if tags else {"tag_ids": []}, "model": kb.get("model")},
                        "$unset": {f: "" for f in self.KB_FIELDS},
                    },
                )
            async for rev in db.prompt_revisions.find({"kb_id": {"$nin": [None, ""]}}, {"kb_id": 1}):
                await db.prompt_revisions.update_one(
                    {"_id": rev["_id"]},
                    {"$set": {"knowledge": {"knowledge_base_id": str(rev["kb_id"]), "same_case": False, "top_k": 5, "max_rounds": None}},
                     "$unset": {"kb_id": ""}},
                )
            await db.prompt_revisions.update_many({"kb_id": {"$exists": True}}, {"$unset": {"kb_id": ""}})
            names = await db.list_collection_names()
            for name in names:
                if name.startswith("kb_vectors_") or name.startswith("queues.kb_index_") or name in (
                    "document_index", "embedding_cache", "kb_reconciliation_locks"
                ):
                    await db.drop_collection(name)
            if "chat_threads" in names:
                await db.chat_threads.delete_many({"kb_id": {"$nin": [None, ""]}})
            return True
        except Exception as e:
            logger.error(f"KnowledgeBasesAsSavedScopes failed: {e}")
            return False

    async def down(self, db) -> bool:
        try:
            async for kb in db.knowledge_bases.find({"scope": {"$exists": True}}):
                await db.knowledge_bases.update_one(
                    {"_id": kb["_id"]},
                    {
                        "$set": {
                            "tag_ids": list((kb.get("scope") or {}).get("tag_ids") or []),
                            "chunker_type": "recursive",
                            "chunk_size": 512,
                            "chunk_overlap": 128,
                            "embedding_model": "text-embedding-3-small",
                            "embedding_dimensions": 1536,
                            "coalesce_neighbors": 1,
                            "reconcile_enabled": False,
                            "status": "active",
                            "document_count": 0,
                            "chunk_count": 0,
                        },
                        "$unset": {"scope": "", "model": ""},
                    },
                )
            async for rev in db.prompt_revisions.find({"knowledge.knowledge_base_id": {"$exists": True}}, {"knowledge": 1}):
                await db.prompt_revisions.update_one(
                    {"_id": rev["_id"]},
                    {"$set": {"kb_id": rev["knowledge"]["knowledge_base_id"]}, "$unset": {"knowledge": ""}},
                )
            return True
        except Exception as e:
            logger.error(f"KnowledgeBasesAsSavedScopes down failed: {e}")
            return False


class RemoveStoredS3BucketName(Migration):
    """The S3 bucket is the install's, ``AWS_S3_BUCKET_NAME``, where the blob store keeps documents
    (docs/blob_storage_backend_plan.md): it is no longer stored in ``cloud_config`` or editable in
    System > AWS. Remove the stored value; a value that differed from the environment's is logged,
    since S3 and Textract now use the environment's bucket."""

    def __init__(self):
        super().__init__(description="Remove the stored S3 bucket name: the bucket is AWS_S3_BUCKET_NAME")

    async def up(self, db) -> bool:
        try:
            env_bucket = (os.getenv("AWS_S3_BUCKET_NAME") or "").strip()
            for name in ("cloud_config", "aws_config"):
                async for doc in db[name].find({"s3_bucket_name": {"$exists": True}}, {"s3_bucket_name": 1}):
                    stored = (doc.get("s3_bucket_name") or "").strip()
                    if stored and stored != env_bucket:
                        logger.warning(
                            f"{name}: the stored S3 bucket {stored!r} differs from AWS_S3_BUCKET_NAME "
                            f"{env_bucket!r}; S3 and Textract now use AWS_S3_BUCKET_NAME"
                        )
                # Kept as legacy_s3_bucket_name: a standalone AMI instance had its bucket only here,
                # and the app's "no blob store" error names it (app/main.py).
                result = await db[name].update_many(
                    {"s3_bucket_name": {"$exists": True}},
                    [{"$set": {"legacy_s3_bucket_name": "$s3_bucket_name"}}, {"$unset": "s3_bucket_name"}],
                )
                if result.modified_count:
                    logger.info(f"Removed the stored S3 bucket name from {result.modified_count} {name} document(s)")
            return True
        except Exception as e:
            logger.error(f"Migration failed: {e}")
            return False

    async def down(self, db) -> bool:
        env_bucket = (os.getenv("AWS_S3_BUCKET_NAME") or "").strip()
        if env_bucket:
            await db.cloud_config.update_many({"type": "aws"}, {"$set": {"s3_bucket_name": env_bucket}})
        return True


MIGRATIONS = [
    OcrKeyMigration(),
    LlmResultFieldsMigration(),
    SchemaJsonSchemaMigration(),
    RenameJsonSchemaToResponseFormat(),
    RemoveSchemaFormatField(),
    AddStableIdentifiers(),
    RenamePromptVersion(),
    RenameSchemaVersion(),
    RemoveSchemaNameField(),
    RenameCollections(),
    UseMongoObjectIDs(),
    MigratePromptNames(),
    MigratePromptOrganizationIDs(),
    MigrateSchemaOrganizationIDs(),
    AddPdfIdToDocuments(),
    RenamePromptIdToPromptRevId(),
    RenameLlmRunsCollection(),
    RemoveLlmModelsAndTokens(),
    AddPromptIdAndVersionToLlmRuns(),
    RenameAwsCredentialsCollection(),
    RenamePromptRevIdToPromptRevid(),
    RenameUserFields(),
    UpgradeTokens(),
    AddAccessTokenUniquenessIndex(),
    AddWebhookDeliveriesIndexes(),
    AddQueueAndCollectionIndexes(),
    AddPromptsListIndexes(),
    AddOrganizationDefaultPromptEnabled(),
    AddQueueVisibilityTimeoutIndexes(),
    FixLegacyProcessingQueueMessages(),
    OcrPayloadTextractEnvelopeMigration(),
    AddKbLexicalSearchIndexes(),
    AddWebhookEndpointsIndexes(),
    BackfillWebhookEndpointsFromOrganizations(),
    AddWebhookDeliveriesWebhookIdIndex(),
    AddAgentThreadsIndexes(),
    RenameAgentThreadsToChatThreads(),
    MigrateAwsAndVertexToCloudConfig(),
    AddGridFSFilesBucketIndexes(),
    BackfillOcrTextMetadataType(),
    AddCredentialsOrgNameUniqueIndex(),
    AddFlowExecutionsFlowsCredentialsListIndexes(),
    AddAccessTokenFingerprint(),
    RenameFlowTriggersEventTypeField(),
    FixKbLexicalSearchIndexFilterFields(),
    EnsureKbSearchIndexes(),
    BackfillDocumentUpdatedAt(),
    OrgPermissionGroupsMigration(),
    UnsetLegacyMemberRoleMigration(),
    MigrateCaseServerIdsMigration(),
    RestrictAccountTokensToSysadminsMigration(),
    RemoveDefaultPrompt(),
    RenameOrganizationsToTeams(),
    KnowledgeBasesAsSavedScopes(),
    RemoveStoredS3BucketName(),
    # Add more migrations here
]

# Set versions based on position in list
for i, migration in enumerate(MIGRATIONS, start=1):
    migration.version = i 