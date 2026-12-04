"""MongoDB Atlas session and application store adapter.

Persists analysis sessions and authentication records to MongoDB Atlas
with TTL expiration, atomic updates, and connection pooling.
"""
from __future__ import annotations

import copy
import logging
import os
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)


def check_mongo_connection(uri: str | None = None, db_name: str | None = None) -> dict[str, Any]:
    """Test connection to MongoDB Atlas and return status."""
    uri = uri or os.getenv("MONGODB_URI", "").strip()
    db_name = db_name or os.getenv("MONGODB_DB_NAME", "ai_data_analysis").strip()
    if not uri:
        return {"configured": False, "connected": False, "detail": "MONGODB_URI not configured"}
    try:
        import pymongo
        client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=4000)
        client.admin.command("ping")
        return {"configured": True, "connected": True, "database": db_name, "detail": "Connected to MongoDB Atlas"}
    except Exception as exc:
        return {"configured": True, "connected": False, "database": db_name, "detail": str(exc)}


class MongoSessionStore:
    """SessionStore adapter for MongoDB Atlas."""

    def __init__(
        self,
        ttl_minutes: int = 60,
        collection_name: str = "sessions",
        uri: str | None = None,
        db_name: str | None = None,
        client: Any | None = None,
    ):
        self._ttl_seconds = ttl_minutes * 60
        self._collection_name = collection_name
        self._uri = uri or os.getenv("MONGODB_URI", "").strip()
        self._db_name = db_name or os.getenv("MONGODB_DB_NAME", "ai_data_analysis").strip()
        self._client = client
        self._db = None
        self._collection = None
        self._indexes_created = False

    def _get_collection(self):
        if self._collection is not None:
            return self._collection
        if self._client is None:
            import pymongo
            self._client = pymongo.MongoClient(
                self._uri,
                serverSelectionTimeoutMS=5000,
                connectTimeoutMS=5000,
                socketTimeoutMS=10000,
                retryWrites=True,
            )
        self._db = self._client[self._db_name]
        self._collection = self._db[self._collection_name]
        if not self._indexes_created:
            try:
                # TTL index for automatic expiry
                self._collection.create_index("expires_at", expireAfterSeconds=0, background=True)
                self._collection.create_index("updated_at", background=True)
                self._indexes_created = True
            except Exception as exc:
                log.warning("Index creation on %s failed: %s", self._collection_name, exc)
        return self._collection

    def _serialize(self, data: Any) -> Any:
        if hasattr(data, "model_dump"):
            return data.model_dump(mode="json")
        return copy.deepcopy(data)

    def _make_expiry(self) -> datetime:
        return datetime.fromtimestamp(time.time() + self._ttl_seconds, tz=timezone.utc)

    @staticmethod
    def _is_expired(doc: dict) -> bool:
        exp = doc.get("expires_at")
        if exp is None:
            return False
        if isinstance(exp, datetime):
            now = datetime.now(timezone.utc)
            exp_utc = exp if exp.tzinfo else exp.replace(tzinfo=timezone.utc)
            return now > exp_utc
        try:
            return time.time() > float(exp)
        except (ValueError, TypeError):
            return False

    def create(self) -> str:
        session_id = str(uuid.uuid4())
        col = self._get_collection()
        now_dt = datetime.now(timezone.utc)
        expires_at = self._make_expiry()
        col.insert_one({
            "_id": session_id,
            "data": None,
            "expires_at": expires_at,
            "created_at": now_dt,
            "updated_at": now_dt,
        })
        return session_id

    def set(self, session_id: str, data: Any) -> None:
        col = self._get_collection()
        now_dt = datetime.now(timezone.utc)
        expires_at = self._make_expiry()
        serialized = self._serialize(data)
        col.update_one(
            {"_id": session_id},
            {"$set": {
                "data": serialized,
                "expires_at": expires_at,
                "updated_at": now_dt,
            }},
            upsert=True,
        )

    def ensure(self, session_id: str, data: Any) -> None:
        """Create a record once without overwriting an existing valid document."""
        col = self._get_collection()
        doc = col.find_one({"_id": session_id})
        if doc is not None:
            if self._is_expired(doc):
                col.delete_one({"_id": session_id})
            else:
                return
        now_dt = datetime.now(timezone.utc)
        expires_at = self._make_expiry()
        serialized = self._serialize(data)
        col.update_one(
            {"_id": session_id},
            {"$setOnInsert": {
                "data": serialized,
                "expires_at": expires_at,
                "created_at": now_dt,
                "updated_at": now_dt,
            }},
            upsert=True,
        )

    def update(self, session_id: str, updater: Callable[[dict], Any], max_retries: int = 5) -> tuple[dict, Any]:
        """Atomically read the document, mutate it, and persist it with optimistic concurrency control."""
        col = self._get_collection()
        for attempt in range(max_retries):
            doc = col.find_one({"_id": session_id})
            if doc is None:
                raise KeyError(session_id)
            if self._is_expired(doc):
                col.delete_one({"_id": session_id})
                raise KeyError(session_id)

            data = doc.get("data")
            if data is None:
                data = {}
            result = updater(data)
            serialized = self._serialize(data)
            now_dt = datetime.now(timezone.utc)
            expires_at = self._make_expiry()

            # Optimistic concurrency check on updated_at
            last_updated_at = doc.get("updated_at")
            query: dict[str, Any] = {"_id": session_id}
            if last_updated_at is not None:
                query["updated_at"] = last_updated_at

            update_res = col.update_one(
                query,
                {"$set": {
                    "data": serialized,
                    "expires_at": expires_at,
                    "updated_at": now_dt,
                }},
            )
            if update_res.matched_count > 0:
                return copy.deepcopy(data), result
            # Contention detected; backoff slightly and retry with latest snapshot
            time.sleep(0.02 * (attempt + 1))

        raise RuntimeError(f"Concurrent update contention on {session_id} exceeded {max_retries} attempts.")

    def update_versioned(
        self,
        session_id: str,
        expected_version: int,
        updater: Callable[[dict], Any],
    ) -> tuple[dict, Any]:
        """Atomic integer-version compare-and-swap using MongoDB filter `{"_id": id, "data.version": expected_version}`."""
        from app.session.store import VersionConflictError

        col = self._get_collection()
        doc = col.find_one({"_id": session_id})
        if doc is None:
            raise KeyError(session_id)
        if self._is_expired(doc):
            col.delete_one({"_id": session_id})
            raise KeyError(session_id)

        data = copy.deepcopy(doc.get("data") or {})
        current_version = int(data.get("version", 1))
        if current_version != expected_version:
            raise VersionConflictError(
                f"Version conflict on {session_id}: expected {expected_version}, found {current_version}"
            )

        result = updater(data)
        data["version"] = current_version + 1
        serialized = self._serialize(data)
        now_dt = datetime.now(timezone.utc)
        expires_at = self._make_expiry()

        update_res = col.update_one(
            {"_id": session_id, "data.version": expected_version},
            {"$set": {
                "data": serialized,
                "expires_at": expires_at,
                "updated_at": now_dt,
            }},
        )
        if update_res.matched_count == 0:
            raise VersionConflictError(
                f"Concurrent version conflict on {session_id} for expected_version={expected_version}"
            )
        return copy.deepcopy(data), result

    def get(self, session_id: str) -> Optional[Any]:
        col = self._get_collection()
        doc = col.find_one({"_id": session_id})
        if doc is None:
            return None
        if self._is_expired(doc):
            col.delete_one({"_id": session_id})
            return None
        return copy.deepcopy(doc.get("data"))

    def exists(self, session_id: str) -> bool:
        col = self._get_collection()
        doc = col.find_one({"_id": session_id})
        if doc is None:
            return False
        if self._is_expired(doc):
            col.delete_one({"_id": session_id})
            return False
        return True

    def delete(self, session_id: str) -> None:
        col = self._get_collection()
        col.delete_one({"_id": session_id})

    def delete_if(self, session_id: str, predicate: Callable[[dict], bool]) -> bool:
        """Atomically delete a document only if `predicate(data)` is True and `data` has not changed."""
        col = self._get_collection()
        doc = col.find_one({"_id": session_id})
        if doc is None:
            return False
        if self._is_expired(doc):
            col.delete_one({"_id": session_id})
            return False
        data = doc.get("data")
        if data is None or not predicate(copy.deepcopy(data)):
            return False
        query: dict[str, Any] = {"_id": session_id, "data": data}
        if doc.get("updated_at") is not None:
            query["updated_at"] = doc["updated_at"]
        res = col.delete_one(query)
        return res.deleted_count > 0

    def prune_expired(self) -> int:
        """MongoDB Atlas TTL index handles expiration automatically, but this ensures explicit cleanup."""
        col = self._get_collection()
        now = time.time()
        now_dt = datetime.now(timezone.utc)
        result = col.delete_many({
            "$or": [
                {"expires_at": {"$lte": now_dt}},
                {"expires_at": {"$lte": now}},
            ]
        })
        return result.deleted_count

    @property
    def active_count(self) -> int:
        col = self._get_collection()
        now_dt = datetime.now(timezone.utc)
        return col.count_documents({"expires_at": {"$gt": now_dt}})

