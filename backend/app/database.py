"""MongoDB connection management and the application's async session facade.

The route layer historically received SQLAlchemy ``AsyncSession`` objects.
``MongoSession`` keeps the small session contract used by those routes while
storing each model as a document in its MongoDB collection.  This allows the
database backend to change without making camera and attendance code aware of
storage details.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import declarative_base
from sqlalchemy.sql.sqltypes import DateTime
from sqlalchemy.sql import Select
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.dml import Delete, Insert, Update

from app.config import Settings
from app.logging import get_logger

logger = get_logger(__name__)
Base = declarative_base()


class _MongoDialect:
    # Some legacy route code chooses its insert builder from this value.  The
    # SQLite builder produces ordinary INSERT objects that MongoSession can
    # translate, without pretending that PostgreSQL is still in use.
    name = "sqlite"


class _MongoBind:
    dialect = _MongoDialect()


class MongoScalarResult:
    def __init__(self, values: list[Any]):
        self.values = values

    def all(self):
        return self.values

    def first(self):
        return self.values[0] if self.values else None

    def one(self):
        if len(self.values) != 1:
            raise ValueError(f"Expected one result, got {len(self.values)}")
        return self.values[0]

    def one_or_none(self):
        if len(self.values) > 1:
            raise ValueError(f"Expected zero or one result, got {len(self.values)}")
        return self.values[0] if self.values else None


class MongoResult:
    def __init__(self, rows: list[Any]):
        self.rows = rows

    def scalars(self):
        return MongoScalarResult([
            row[0] if isinstance(row, tuple) and len(row) == 1 else row
            for row in self.rows
        ])

    def scalar(self):
        return self.scalars().first()

    def scalar_one(self):
        return self.scalars().one()

    def scalar_one_or_none(self):
        return self.scalars().one_or_none()

    def all(self):
        return self.rows

    def mappings(self):
        return [
            row if isinstance(row, dict) else dict(row._mapping)
            for row in self.rows
        ]


def _model_for_statement(statement):
    for description in getattr(statement, "column_descriptions", ()):
        entity = description.get("entity")
        if entity is not None and hasattr(entity, "__table__"):
            return entity
    for table in getattr(statement, "get_final_froms", lambda: ())():
        model = _model_for_table(table)
        if model is not None:
            return model
    return None


def _model_for_table(table):
    table_name = getattr(table, "name", None)
    for mapper in Base.registry.mappers:
        if mapper.local_table.name == table_name:
            return mapper.class_
    return None


def _apply_column_defaults(obj: Any, now: datetime, *, apply_onupdate: bool = False) -> bool:
    changed = False
    for column in inspect(obj.__class__).columns:
        value = getattr(obj, column.key, None)
        default = column.default
        if value is None and default is not None and default.is_scalar:
            setattr(obj, column.key, default.arg)
            value = default.arg
            changed = True
        if not isinstance(column.type, DateTime):
            continue
        server_default = getattr(column.server_default, "arg", None)
        onupdate = getattr(column.onupdate, "arg", None)
        if value is None and getattr(server_default, "name", None) == "now":
            setattr(obj, column.key, now)
            changed = True
        elif apply_onupdate and getattr(onupdate, "name", None) == "now":
            setattr(obj, column.key, now)
            changed = True
    return changed


def _value_for(row: Any, expression: Any):
    visit_name = getattr(expression, "__visit_name__", None)
    if visit_name in {"true", "false", "null"}:
        return {"true": True, "false": False, "null": None}[visit_name]
    if getattr(expression, "table", None) is None:
        if hasattr(expression, "value"):
            return expression.value
        key = getattr(expression, "key", None)
        if key is not None and not isinstance(row, dict):
            return getattr(row, key, None)
    if isinstance(row, dict):
        model = _model_for_table(getattr(expression, "table", None))
        if model in row and getattr(expression, "key", None) is not None:
            return getattr(row[model], expression.key, None)
    key = getattr(expression, "key", None)
    if key is not None:
        return getattr(row, key, None)
    return getattr(expression, "value", expression)


def _matches(row: Any, clause: Any) -> bool:
    """Evaluate the simple SQLAlchemy predicates used by the API routes."""
    if clause is None:
        return True
    clauses = getattr(clause, "clauses", None)
    if clauses is not None:
        name = getattr(getattr(clause, "operator", None), "__name__", "")
        values = [_matches(row, item) for item in clauses]
        return all(values) if name == "and_" else any(values)

    left = getattr(clause, "left", None)
    right = getattr(clause, "right", None)
    operator = getattr(clause, "operator", None)
    if left is None or right is None or operator is None:
        return True
    actual = _value_for(row, left)
    expected = _value_for(row, right) if hasattr(right, "key") else getattr(right, "value", right)
    name = getattr(operator, "__name__", "")
    if name in {"eq", "is_"}:
        return actual == expected
    if name in {"ne", "is_not"}:
        return actual != expected
    if name == "in_op":
        return actual in expected
    if name == "not_in_op":
        return actual not in expected
    if name == "ge":
        return actual >= expected
    if name == "gt":
        return actual > expected
    if name == "le":
        return actual <= expected
    if name == "lt":
        return actual < expected
    return True


class MongoSession:
    """Async persistence facade used by the existing FastAPI handlers."""

    def __init__(self, database):
        self.database = database
        self._pending: list[Any] = []

    def _collection(self, model):
        return self.database[model.__tablename__]

    @staticmethod
    def _primary_key(model, obj):
        keys = [key.name for key in inspect(model).primary_key]
        values = tuple(getattr(obj, key, None) for key in keys)
        return values[0] if len(values) == 1 else values

    @staticmethod
    def _document(obj):
        return {
            column.key: getattr(obj, column.key, None)
            for column in inspect(obj.__class__).columns
        }

    @staticmethod
    def _object(model, document):
        obj = model(**{key: value for key, value in document.items() if key != "_id"})
        _apply_column_defaults(obj, datetime.now(timezone.utc).replace(tzinfo=None))
        return obj

    async def _materialize(self, model, document):
        obj = self._object(model, document)
        normalized = self._document(obj)
        stored = {key: value for key, value in document.items() if key != "_id"}
        if normalized != stored:
            key_names = [key.name for key in inspect(model).primary_key]
            identity = self._primary_key(model, obj)
            values = identity if isinstance(identity, tuple) else (identity,)
            query = dict(zip(key_names, values))
            await self._collection(model).replace_one(query, normalized, upsert=True)
        return obj

    async def _all(self, model):
        rows = []
        async for document in self._collection(model).find({}):
            rows.append(await self._materialize(model, document))
        return rows

    async def get(self, model, identity):
        keys = [key.name for key in inspect(model).primary_key]
        values = identity if isinstance(identity, tuple) else (identity,)
        query = dict(zip(keys, values))
        document = await self._collection(model).find_one(query)
        return await self._materialize(model, document) if document else None

    async def execute(self, statement):
        if isinstance(statement, Select):
            model = _model_for_statement(statement)
            if model is None:
                return MongoResult([])
            contexts = [{model: row} for row in await self._all(model)]
            for join in getattr(statement, "_setup_joins", ()):
                joined_model = _model_for_table(join[0])
                if joined_model is None:
                    continue
                joined_rows = await self._all(joined_model)
                expanded = []
                for context in contexts:
                    for joined_row in joined_rows:
                        candidate = {**context, joined_model: joined_row}
                        if _matches(candidate, join[1]):
                            expanded.append(candidate)
                contexts = expanded
            where = getattr(statement, "whereclause", None)
            if where is not None:
                contexts = [context for context in contexts if _matches(context, where)]
            descriptions = getattr(statement, "column_descriptions", ())
            if any(isinstance(description.get("expr"), FunctionElement) for description in descriptions):
                group_by = getattr(statement, "_group_by_clauses", ())
                if group_by:
                    grouped = {}
                    for context in contexts:
                        key = tuple(_value_for(context, expression) for expression in group_by)
                        grouped.setdefault(key, []).append(context)
                    rows = []
                    for key, group_contexts in grouped.items():
                        rows.append(tuple(
                            len(group_contexts) if isinstance(description["expr"], FunctionElement)
                            else _value_for(group_contexts[0], description["expr"])
                            for description in descriptions
                        ))
                    return MongoResult(rows)
                return MongoResult([(len(contexts),)])
            rows = contexts
            for ordering in reversed(getattr(statement, "_order_by_clauses", ())):
                expression = getattr(ordering, "element", ordering)
                key = getattr(expression, "key", None)
                if key:
                    modifier = getattr(ordering, "modifier", None)
                    reverse = getattr(modifier, "__name__", "") == "desc_op"
                    rows.sort(key=lambda context: _value_for(context, expression), reverse=reverse)
            offset = statement._offset or 0
            rows = rows[offset:]
            if statement._limit is not None:
                rows = rows[:statement._limit]
            if descriptions and not any(description.get("expr") is model for description in descriptions):
                rows = [tuple(_value_for(context, description["expr"]) for description in descriptions) for context in rows]
            else:
                rows = [context[model] for context in rows]
            return MongoResult(rows)

        if isinstance(statement, Delete):
            model = _model_for_table(statement.table)
            if model is None:
                return MongoResult([])
            rows = await self._all(model)
            where = getattr(statement, "whereclause", None)
            returning = getattr(statement, "_returning", ())
            deleted = []
            for row in rows:
                if where is None or _matches(row, where):
                    if returning:
                        deleted.append({
                            expression.key: _value_for(row, expression)
                            for expression in returning
                        })
                    await self.delete(row)
            return MongoResult(deleted)

        if isinstance(statement, Insert):
            model = _model_for_table(statement.table)
            if model is not None:
                raw_rows = getattr(statement, "_multi_values", ())
                if raw_rows:
                    rows = [dict(row) for row in raw_rows[0]]
                else:
                    rows = [dict(getattr(statement, "_values", {}) or {})]
                inserted = []
                for raw in rows:
                    values = {
                        getattr(column, "key", column): getattr(value, "value", value)
                        for column, value in raw.items()
                    }
                    obj = model(**values)
                    self.add(obj)
                    inserted.append(obj)
                await self.commit()
                returning = getattr(statement, "_returning", ())
                if returning:
                    return MongoResult([
                        tuple(_value_for(obj, expression) for expression in returning)
                        for obj in inserted
                    ])
            return MongoResult([])

        if isinstance(statement, Update):
            model = _model_for_table(statement.table)
            if model is not None:
                where = getattr(statement, "whereclause", None)
                values = statement.compile().params
                for row in await self._all(model):
                    if where is None or _matches(row, where):
                        for key, value in values.items():
                            if hasattr(row, key):
                                setattr(row, key, value)
                        self.add(row)
                await self.commit()
            return MongoResult([])
        return MongoResult([])

    async def scalars(self, statement):
        return (await self.execute(statement)).scalars()

    async def scalar(self, statement):
        return (await self.execute(statement)).scalar()

    def add(self, obj):
        self._pending.append(obj)

    def add_all(self, objects):
        self._pending.extend(objects)

    async def flush(self):
        await self._write_pending()

    async def commit(self):
        await self._write_pending()

    async def _write_pending(self):
        next_ids: dict[tuple[type, str], int] = {}
        for obj in self._pending:
            identity = self._primary_key(obj.__class__, obj)
            key_names = [key.name for key in inspect(obj.__class__).primary_key]
            if identity is None or (isinstance(identity, tuple) and any(value is None for value in identity)):
                for key in inspect(obj.__class__).primary_key:
                    if getattr(obj, key.name, None) is None:
                        try:
                            python_type = key.type.python_type
                        except NotImplementedError:
                            python_type = int
                        if python_type is str:
                            setattr(obj, key.name, __import__("uuid").uuid4().hex)
                        else:
                            counter_key = (obj.__class__, key.name)
                            if counter_key not in next_ids:
                                last = await self._collection(obj.__class__).find_one(sort=[(key.name, -1)])
                                next_ids[counter_key] = (last.get(key.name, 0) if last else 0) + 1
                            setattr(obj, key.name, next_ids[counter_key])
                            next_ids[counter_key] += 1
                identity = self._primary_key(obj.__class__, obj)
            now = datetime.now(timezone.utc).replace(tzinfo=None)
            _apply_column_defaults(obj, now, apply_onupdate=True)
            document = self._document(obj)
            query = dict(zip(key_names, identity if isinstance(identity, tuple) else (identity,)))
            await self._collection(obj.__class__).replace_one(query, document, upsert=True)
        self._pending.clear()

    async def refresh(self, obj):
        fresh = await self.get(obj.__class__, self._primary_key(obj.__class__, obj))
        if fresh:
            for key in self._document(fresh):
                setattr(obj, key, getattr(fresh, key))

    async def delete(self, obj):
        identity = self._primary_key(obj.__class__, obj)
        keys = [key.name for key in inspect(obj.__class__).primary_key]
        values = identity if isinstance(identity, tuple) else (identity,)
        await self._collection(obj.__class__).delete_one(dict(zip(keys, values)))

    async def rollback(self):
        self._pending.clear()

    def get_bind(self):
        return _MongoBind()

    async def close(self):
        self._pending.clear()

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        if exc_type:
            await self.rollback()
        await self.close()


class Database:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = None
        # ``engine`` is retained as a compatibility alias for diagnostics and
        # older integrations that only checked whether a connection existed.
        self.engine = None
        self.mongo = None
        self.async_session_maker = None

    async def initialize(self) -> None:
        logger.info("Initializing MongoDB connection")
        self.client = AsyncIOMotorClient(self.settings.database.mongo_url)
        self.engine = self.client
        self.mongo = self.client[self.settings.database.name]
        self.async_session_maker = lambda: MongoSession(self.mongo)
        logger.info("MongoDB connection initialized")

    async def close(self) -> None:
        if self.client:
            self.client.close()
            self.mongo = None

    @asynccontextmanager
    async def get_session(self):
        if not self.async_session_maker:
            raise RuntimeError("Database not initialized")
        session = self.async_session_maker()
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()

    async def health_check(self) -> bool:
        try:
            return bool(self.client and await self.client.admin.command("ping"))
        except Exception as exc:
            logger.error(f"MongoDB health check failed: {exc}")
            return False


_database: Database | None = None


def get_database() -> Database:
    if _database is None:
        raise RuntimeError("Database not initialized")
    return _database


def initialize_database(settings: Settings) -> Database:
    global _database
    _database = Database(settings)
    return _database
