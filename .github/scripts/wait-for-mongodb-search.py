"""Wait until the CI MongoDB service accepts connections and can create search indexes (mongot up).

Used by .github/workflows/tests.yml before `uv run tests` / `uv run tests ts`. Exits non-zero after
about two minutes.
"""

import sys
import time

import pymongo

URI = "mongodb://localhost:27017/?directConnection=true"

for attempt in range(1, 61):
    try:
        client = pymongo.MongoClient(URI, serverSelectionTimeoutMS=2000)
        coll = client["ci_search_probe"]["probe"]
        coll.update_one({"_id": "probe"}, {"$set": {"embedding": [0.0] * 4}}, upsert=True)
        client["ci_search_probe"].command({
            "createSearchIndexes": "probe",
            "indexes": [{
                "name": "probe_index",
                "type": "vectorSearch",
                "definition": {"fields": [{"type": "vector", "path": "embedding", "numDimensions": 4, "similarity": "cosine"}]},
            }],
        })
        client.drop_database("ci_search_probe")
        print(f"MongoDB and search ready (attempt {attempt})")
        sys.exit(0)
    except Exception as e:  # not up yet, or mongot still starting
        print(f"waiting for MongoDB search (attempt {attempt}): {str(e)[:120]}")
        time.sleep(2)

sys.exit("MongoDB search did not become ready")
