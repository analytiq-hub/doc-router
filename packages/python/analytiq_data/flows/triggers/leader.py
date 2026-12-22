from __future__ import annotations

"""MongoDB-based leader election for the flow trigger scheduler."""

import logging
import os
import socket


logger = logging.getLogger(__name__)


def default_holder_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


class FlowSchedulerLeader:
    """
    Single-leader lease stored in ``flow_scheduler_leader``.

    Only the holder should execute cron/poll ticks (mirrors n8n ``isLeader`` gate).
    """

    def __init__(self, db, *, holder_id: str | None = None, ttl_secs: int = 30) -> None:
        self._db = db
        self._holder_id = holder_id or default_holder_id()
        self._ttl_secs = max(5, int(ttl_secs))
        self.is_leader = False

    @property
    def holder_id(self) -> str:
        return self._holder_id

    async def renew(self) -> bool:
        """Take or renew the lease, on the database's clock.

        The holder renews; anyone takes an expired lease. Both are one conditional update
        compared against ``$$NOW`` (the server's clock, not this host's, so hosts whose clocks
        drift cannot both see the lease as theirs). A renewal that fails, or raises, leaves this
        process not leading."""
        self.is_leader = False
        coll = self._db.flow_scheduler_leader
        lease = [
            {
                "$set": {
                    "holder": self._holder_id,
                    "expires_at": {"$add": ["$$NOW", self._ttl_secs * 1000]},
                    "updated_at": "$$NOW",
                }
            }
        ]
        res = await coll.update_one(
            {
                "_id": "leader",
                "$expr": {
                    "$or": [
                        {"$eq": ["$holder", self._holder_id]},
                        {"$lte": ["$expires_at", "$$NOW"]},
                    ]
                },
            },
            lease,
        )
        if res.matched_count == 1:
            self.is_leader = True
            return True
        # No lease yet: create it, leaving one another process holds as it is ($ifNull keeps it).
        await coll.update_one(
            {"_id": "leader"},
            [
                {
                    "$set": {
                        "holder": {"$ifNull": ["$holder", self._holder_id]},
                        "expires_at": {
                            "$ifNull": ["$expires_at", {"$add": ["$$NOW", self._ttl_secs * 1000]}]
                        },
                        "updated_at": {"$ifNull": ["$updated_at", "$$NOW"]},
                    }
                }
            ],
            upsert=True,
        )
        doc = await coll.find_one({"_id": "leader"}, {"holder": 1})
        self.is_leader = bool(doc and doc.get("holder") == self._holder_id)
        return self.is_leader

    async def release(self) -> None:
        await self._db.flow_scheduler_leader.update_one(
            {"_id": "leader", "holder": self._holder_id},
            [{"$set": {"expires_at": "$$NOW"}}],
        )
        self.is_leader = False
