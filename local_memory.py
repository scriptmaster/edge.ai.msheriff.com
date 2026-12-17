"""Explicit administrator facts stored in the local SurrealDB database."""
import hashlib
import re
from contextlib import contextmanager

from model import ModelError

STOPWORDS = set("a an the is are was were what who how when where why do does did of to in at on and or for s my me i you your please tell about it".split())


class MemoryStoreError(ModelError):
    pass


def terms(text):
    words = re.findall(r"[^\W_]+", text.casefold())
    return list(dict.fromkeys(word for word in words if word not in STOPWORDS))[:32]


def validate_text(value, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise MemoryStoreError(f"Enter 1 to {maximum} characters.", 400)
    return value.strip()


def fact_json(row):
    return {
        "id": str(row["id"]),
        "text": row["text"],
        "updated_at": str(row.get("updated_at", "")),
    }


class LocalMemory:
    def __init__(self, config, factory=None):
        self.config = config
        self.factory = factory

    @contextmanager
    def connection(self):
        names = ["URL", "NAMESPACE", "DATABASE", "USERNAME", "PASSWORD"]
        values = {name: self.config.get("EDGE_SURREALDB_" + name) for name in names}
        if not all(values.values()):
            raise MemoryStoreError("Local memory is not configured.")
        try:
            # Load the SDK only for explicit memory operations. Public chat
            # and status polling never connect or load another model.
            from surrealdb import Surreal
            factory = self.factory or Surreal
            with factory(values["URL"], timeout=5) as db:
                db.signin({
                    "namespace": values["NAMESPACE"],
                    "database": values["DATABASE"],
                    "username": values["USERNAME"],
                    "password": values["PASSWORD"],
                })
                db.use(values["NAMESPACE"], values["DATABASE"])
                yield db
        except MemoryStoreError:
            raise
        except Exception:
            # SDK errors can include provider details. Keep them out of API
            # responses and application logs, including credential values.
            raise MemoryStoreError("Local memory is unavailable. Try again later.") from None

    def remember(self, text):
        text = validate_text(text, 2000)
        tokens = terms(text)
        if not tokens:
            raise MemoryStoreError("Enter a fact with searchable words.", 400)
        key = hashlib.sha256(text.encode()).hexdigest()
        with self.connection() as db:
            rows = db.query(
                "UPSERT type::record('fact', $key) SET text = $text, "
                "tokens = $tokens, updated_at = time::now() RETURN AFTER;",
                {"key": key, "text": text, "tokens": tokens},
            ).first()
            if not isinstance(rows, list) or not rows:
                raise MemoryStoreError("Local memory could not save this fact.")
            return fact_json(rows[0])

    def recall(self, query):
        query = validate_text(query, 500)
        keywords = terms(query)
        if not keywords:
            raise MemoryStoreError("Use a name or keyword to recall facts.", 400)
        with self.connection() as db:
            rows = db.query(
                "SELECT id, text, updated_at, "
                "array::len(array::intersect(tokens, $terms)) AS score "
                "FROM fact WHERE tokens CONTAINSANY $terms "
                "ORDER BY score DESC, updated_at DESC LIMIT 10;",
                {"terms": keywords},
            ).first()
            return [fact_json(row) for row in rows]
