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
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern
from sqlalchemy import UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.inspection import inspect
from sqlalchemy.orm import declarative_base
from sqlalchemy.sql.sqltypes import DateTime
from sqlalchemy.sql import Select
from sqlalchemy.sql.elements import BindParameter, BooleanClauseList, Grouping, Label, UnaryExpression
from sqlalchemy.sql.selectable import Join
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.dml import Delete, Insert, Update

from app.camera_credentials import CameraCredentialCipher, FIELDS as CAMERA_SECRET_FIELDS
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

    def __iter__(self):
        return iter(self.values)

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
            row[0] if isinstance(row, tuple) else row
            for row in self.rows
        ])

    def scalar(self):
        return self.scalars().first()

    def scalar_one(self):
        return self.scalars().one()

    def scalar_one_or_none(self):
        return self.scalars().one_or_none()

    def first(self):
        return self.rows[0] if self.rows else None

    def all(self):
        return self.rows

    def mappings(self):
        return [
            row if isinstance(row, dict) else dict(row._mapping)
            for row in self.rows
        ]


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
        if value is None and default is not None:
            if default.is_scalar:
                setattr(obj, column.key, default.arg)
                value = default.arg
                changed = True
            elif default.is_callable:
                computed = default.arg(None)
                setattr(obj, column.key, computed)
                value = computed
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


_COMPARISONS = {
    "eq": "$eq", "is_": "$eq", "ne": "$ne", "is_not": "$ne",
    "gt": "$gt", "ge": "$gte", "lt": "$lt", "le": "$lte",
    "in_op": "$in", "not_in_op": "$nin",
}


def _field(column, base_model):
    table = getattr(column, "table", None)
    model = _model_for_table(table)
    if model is None:
        raise NotImplementedError(f"Unsupported MongoDB column expression: {type(column).__name__}")
    return column.key if model is base_model else f"_join_{table.name}.{column.key}"


def _constant(expression):
    if isinstance(expression, BindParameter):
        return expression.value
    literals = {"true": True, "false": False, "null": None}
    if getattr(expression, "__visit_name__", None) in literals:
        return literals[expression.__visit_name__]
    if isinstance(expression, FunctionElement) and getattr(expression, "name", None) == "now":
        return datetime.now(timezone.utc).replace(tzinfo=None)
    raise NotImplementedError(f"Unsupported MongoDB comparison value: {type(expression).__name__}")


def _terms(clause):
    if clause is None:
        return ()
    if isinstance(clause, BooleanClauseList) and clause.operator.__name__ == "and_":
        return clause.clauses
    return (clause,)


def _predicate(clause, base_model):
    if isinstance(clause, Grouping):
        return _predicate(clause.element, base_model)
    if isinstance(clause, BooleanClauseList):
        operator = {"and_": "$and", "or_": "$or"}[clause.operator.__name__]
        return {operator: [_predicate(term, base_model) for term in clause.clauses]}
    if getattr(clause, "__visit_name__", None) in {"true", "false"}:
        return {"$expr": _constant(clause)}
    operator = _COMPARISONS.get(getattr(getattr(clause, "operator", None), "__name__", ""))
    if operator is None:
        raise NotImplementedError(f"Unsupported MongoDB predicate: {type(clause).__name__}")
    field = _field(clause.left, base_model)
    value = _constant(clause.right)
    if operator in {"$in", "$nin"}:
        value = list(value)
    return {field: {operator: value}}


def _filter(clause, model):
    return _predicate(clause, model) if clause is not None else {}


def _join_chain(source):
    if not isinstance(source, Join):
        return _model_for_table(source), []
    base, joins = _join_chain(source.left)
    model = _model_for_table(source.right)
    if base is None or model is None or source.isouter or source.full:
        raise NotImplementedError("MongoDB requires a mapped inner join")
    condition = source.onclause
    if getattr(getattr(condition, "operator", None), "__name__", "") != "eq":
        raise NotImplementedError("MongoDB requires an equality join")
    foreign, local = condition.left, condition.right
    if _model_for_table(foreign.table) is not model:
        foreign, local = local, foreign
    if _model_for_table(foreign.table) is not model or _model_for_table(local.table) is model:
        raise NotImplementedError("MongoDB cannot translate this join")
    name = f"_join_{model.__tablename__}"
    return base, joins + [
        {"$lookup": {"from": model.__tablename__, "localField": _field(local, base),
                     "foreignField": foreign.key, "as": name}},
        {"$unwind": f"${name}"},
    ]


def _accumulator(expression, base):
    if expression.name == "count":
        return {"$sum": 1}
    if expression.name in {"avg", "min", "max", "sum"}:
        column, = expression.clauses
        return {"$" + expression.name: "$" + _field(column, base)}
    raise NotImplementedError(f"Unsupported MongoDB aggregate: {expression.name}")


class MongoSession:
    """Translate the application's mapped queries and unit of work to MongoDB."""

    def __init__(self, database, *, transactions=False, camera_cipher=None):
        self.database = database
        self.transactions = transactions
        self.camera_cipher = camera_cipher
        self._session = None
        self._new = {}
        self._loaded = {}

    def _collection(self, model):
        return self.database[model.__tablename__]

    async def _options(self):
        if not self.transactions:
            return {}
        if self._session is None:
            self._session = await self.database.client.start_session()
        if not self._session.in_transaction:
            self._session.start_transaction(read_concern=ReadConcern("snapshot"), write_concern=WriteConcern("majority"))
        return {"session": self._session}

    @staticmethod
    def _identity_filter(model, identity):
        keys = [key.key for key in inspect(model).primary_key]
        values = identity if isinstance(identity, tuple) else (identity,)
        return dict(zip(keys, values, strict=True))

    @staticmethod
    def _document(obj):
        return {column.key: getattr(obj, column.key, None) for column in inspect(type(obj)).columns}

    def _encode(self, model, document):
        if not self.camera_cipher:
            return document.copy()
        fields = CAMERA_SECRET_FIELDS.get(model.__tablename__, ())
        return {key: self.camera_cipher.encrypt(value) if key in fields and value else value
                for key, value in document.items()}

    def _load(self, model, document, *, track=True):
        values = {column.key: document[column.key] for column in inspect(model).columns if column.key in document}
        for key in CAMERA_SECRET_FIELDS.get(model.__tablename__, ()):
            value = values.get(key)
            if CameraCredentialCipher.is_encrypted(value):
                if self.camera_cipher is None:
                    raise RuntimeError("An encrypted camera configuration requires CAMERA_CREDENTIAL_KEY")
                values[key] = self.camera_cipher.decrypt(value)
        obj = model(**values)
        _apply_column_defaults(obj, datetime.now(timezone.utc).replace(tzinfo=None))
        if track:
            self._loaded[id(obj)] = (obj, self._document(obj))
        return obj

    async def get(self, model, identity):
        query = self._identity_filter(model, identity)
        doc = await self._collection(model).find_one(query, **await self._options())
        return self._load(model, doc) if doc else None

    async def _select(self, statement):
        source, = statement.get_final_froms()
        base, joins = _join_chain(source)
        if base is None or statement._distinct or statement._having_criteria:
            raise NotImplementedError("Unsupported MongoDB select")
        filters = [_predicate(term, base) for term in _terms(statement.whereclause)]
        local, joined = filters, []
        if joins:
            # Push simple base-table filters ahead of the lookups.
            local = [condition for condition in filters
                     if all(not key.startswith(("$", "_join_")) for key in condition)]
            joined = [condition for condition in filters if condition not in local]

        pipeline = [{"$match": query} for query in local] + joins
        pipeline.extend({"$match": query} for query in joined)

        expressions = [column["expr"] for column in statement.column_descriptions]
        fields = [expr.element if isinstance(expr, Label) else expr for expr in expressions]
        grouping = statement._group_by_clauses
        if grouping or any(isinstance(expr, FunctionElement) for expr in fields):
            group = {"_id": {f"k{i}": "$" + _field(expr, base) for i, expr in enumerate(grouping)} or None}
            result_fields = []
            for i, expr in enumerate(fields):
                if isinstance(expr, FunctionElement):
                    key = f"v{i}"
                    group[key] = _accumulator(expr, base)
                    result_fields.append((key, 0 if expr.name == "count" else None))
                else:
                    index = [_field(column, base) for column in grouping].index(_field(expr, base))
                    result_fields.append((f"_id.k{index}", None))
            if statement._order_by_clauses or statement._limit is not None or statement._offset:
                raise NotImplementedError("MongoDB aggregate ordering and pagination are unsupported")
            pipeline.append({"$group": group})
            docs = await self._aggregate(base, pipeline)
            if not docs and not grouping:
                return MongoResult([tuple(default for _, default in result_fields)])
            return MongoResult([tuple(self._read_field(doc, key) for key, _ in result_fields) for doc in docs])

        sort = {}
        for i, order in enumerate(statement._order_by_clauses):
            expression = order.element if isinstance(order, UnaryExpression) else order
            direction = -1 if getattr(getattr(order, "modifier", None), "__name__", "") == "desc_op" else 1
            if getattr(expression, "__visit_name__", None) == "binary":
                if expression.operator.__name__ != "eq":
                    raise NotImplementedError("Unsupported MongoDB sort expression")
                field = f"_sort_{i}"
                pipeline.append({"$set": {field: {"$eq": [
                    "$" + _field(expression.left, base), {"$literal": _constant(expression.right)},
                ]}}})
            else:
                field = _field(expression, base)
            sort[field] = direction
        if sort:
            pipeline.append({"$sort": sort})
        if statement._offset:
            pipeline.append({"$skip": statement._offset})
        if statement._limit is not None:
            if statement._limit == 0:
                return MongoResult([])
            pipeline.append({"$limit": statement._limit})
        if all(not hasattr(expr, "__table__") for expr in fields):
            pipeline.append({"$project": {**{_field(expr, base): 1 for expr in fields}, "_id": 0}})
        docs = await self._aggregate(base, pipeline)
        rows = [tuple(self._select_value(doc, expr, base) for expr in fields) for doc in docs]
        if len(fields) == 1 and hasattr(fields[0], "__table__"):
            return MongoResult([row[0] for row in rows])
        return MongoResult(rows)

    async def _aggregate(self, model, pipeline):
        cursor = self._collection(model).aggregate(pipeline, **await self._options())
        return [document async for document in cursor]

    @staticmethod
    def _read_field(doc, key):
        for part in key.split("."):
            doc = doc.get(part)
            if doc is None:
                break
        return doc

    def _select_value(self, doc, expr, base):
        if hasattr(expr, "__table__"):
            source = doc if expr is base else doc[f"_join_{expr.__tablename__}"]
            return self._load(expr, source)
        return self._read_field(doc, _field(expr, base))

    async def execute(self, statement, parameters=None):
        if isinstance(statement, Select) and parameters is None:
            return await self._select(statement)
        if not isinstance(statement, (Insert, Update, Delete)):
            raise NotImplementedError(f"Unsupported MongoDB statement: {type(statement).__name__}")
        model = _model_for_table(statement.table)
        if model is None:
            raise NotImplementedError("MongoDB writes require a mapped table")
        returning = statement._returning
        try:
            if isinstance(statement, Insert):
                return await self._insert(statement, model, parameters)
            if parameters is not None:
                raise NotImplementedError("Unexpected MongoDB write parameters")
            query = _filter(statement.whereclause, model)
            collection = self._collection(model)
            options = await self._options()
            if isinstance(statement, Delete):
                if not returning:
                    await collection.delete_many(query, **options)
                    return MongoResult([])
                projection = {expr.key: 1 for expr in returning}
                rows = []
                while doc := await collection.find_one_and_delete(query, projection=projection, **options):
                    rows.append({expr.key: doc.get(expr.key) for expr in returning})
                return MongoResult(rows)
            if returning:
                raise NotImplementedError("MongoDB update returning is unsupported")
            changes = {getattr(key, "key", key): _constant(value) for key, value in statement._values.items()}
            await collection.update_many(query, {"$set": self._encode(model, changes)}, **options)
            return MongoResult([])
        except DuplicateKeyError as exc:
            raise IntegrityError("MongoDB uniqueness constraint", None, exc) from exc

    async def _insert(self, statement, model, parameters):
        raw = statement._multi_values
        if raw and (len(raw) != 1 or parameters is not None):
            raise NotImplementedError("Unsupported MongoDB insert parameters")
        fixed = {getattr(key, "key", key): _constant(value)
                 for key, value in (statement._values or {}).items()}
        rows = raw[0] if raw else ([parameters] if isinstance(parameters, dict) else parameters)
        conflict = getattr(statement, "_post_values_clause", None)
        options = await self._options()
        collection = self._collection(model)
        result = []
        for values in rows if rows is not None else [{}]:
            normalized_values = {
                getattr(key, "key", key): _constant(value) if isinstance(value, BindParameter) else value
                for key, value in values.items()
            }
            doc = await self._prepare(model(**{**fixed, **normalized_values}))
            if conflict is None:
                await collection.insert_one(self._encode(model, doc), **options)
            else:
                if model.__tablename__ in CAMERA_SECRET_FIELDS:
                    raise NotImplementedError("Camera configuration upserts require the model interface")
                keys = conflict.inferred_target_elements
                if not keys or getattr(conflict, "inferred_target_whereclause", None) is not None:
                    raise NotImplementedError("MongoDB upsert requires explicit conflict fields")
                query = {getattr(key, "key", key): doc[getattr(key, "key", key)] for key in keys}
                changes = {}
                for key, expr in getattr(conflict, "update_values_to_set", ()):
                    if getattr(getattr(expr, "table", None), "name", None) != "excluded":
                        raise NotImplementedError("MongoDB upsert only supports copies from the inserted row")
                    changes[getattr(key, "key", key)] = doc[expr.key]
                update = {"$setOnInsert": {key: value for key, value in doc.items() if key not in changes}}
                if changes:
                    update["$set"] = changes
                    doc = await collection.find_one_and_update(
                        query, update, upsert=True, return_document=ReturnDocument.AFTER, **options,
                    )
                else:
                    outcome = await collection.update_one(query, update, upsert=True, **options)
                    if outcome.upserted_id is None:
                        continue
            if statement._returning:
                result.append(tuple(doc.get(expr.key) for expr in statement._returning))
        return MongoResult(result)

    async def scalars(self, statement):
        return (await self.execute(statement)).scalars()

    async def scalar(self, statement):
        return (await self.execute(statement)).scalar()

    def add(self, obj):
        if id(obj) not in self._loaded:
            self._new[id(obj)] = obj

    def add_all(self, objects):
        for obj in objects:
            self.add(obj)

    async def _prepare(self, obj):
        model = type(obj)
        for key in inspect(model).primary_key:
            if getattr(obj, key.key, None) is not None:
                continue
            if len(inspect(model).primary_key) != 1:
                raise ValueError("MongoDB composite keys must be supplied")
            if key.type.python_type is str:
                value = uuid4().hex
            else:
                counter = await self.database["_id_counters"].find_one_and_update(
                    {"_id": model.__tablename__}, {"$inc": {"value": 1}},
                    upsert=True, return_document=ReturnDocument.AFTER,
                )
                value = counter["value"]
            setattr(obj, key.key, value)
        _apply_column_defaults(obj, datetime.now(timezone.utc).replace(tzinfo=None))
        return self._document(obj)

    async def flush(self):
        try:
            for obj_id, obj in list(self._new.items()):
                doc = await self._prepare(obj)
                await self._collection(type(obj)).insert_one(self._encode(type(obj), doc), **await self._options())
                self._loaded[obj_id] = (obj, doc)
                del self._new[obj_id]
            for obj_id, (obj, previous) in list(self._loaded.items()):
                changes = {key: value for key, value in self._document(obj).items() if value != previous[key]}
                if not changes:
                    continue
                keys = [key.key for key in inspect(type(obj)).primary_key]
                if any(key in changes for key in keys):
                    raise ValueError("MongoDB primary keys cannot be changed")
                _apply_column_defaults(obj, datetime.now(timezone.utc).replace(tzinfo=None), apply_onupdate=True)
                doc = self._document(obj)
                changes = {key: value for key, value in doc.items() if value != previous[key]}
                await self._collection(type(obj)).update_one(
                    {key: previous[key] for key in keys}, {"$set": self._encode(type(obj), changes)},
                    **await self._options(),
                )
                self._loaded[obj_id] = (obj, doc)
        except DuplicateKeyError as exc:
            raise IntegrityError("MongoDB uniqueness constraint", None, exc) from exc

    async def commit(self):
        await self.flush()
        if self._session is not None and self._session.in_transaction:
            await self._session.commit_transaction()

    async def refresh(self, obj):
        keys = [key.key for key in inspect(type(obj)).primary_key]
        query = {key: getattr(obj, key) for key in keys}
        doc = await self._collection(type(obj)).find_one(query, **await self._options())
        if doc:
            values = self._document(self._load(type(obj), doc, track=False))
            for key, value in values.items():
                setattr(obj, key, value)
            self._loaded[id(obj)] = (obj, values)

    async def delete(self, obj):
        keys = [key.key for key in inspect(type(obj)).primary_key]
        await self._collection(type(obj)).delete_one(
            {key: getattr(obj, key) for key in keys}, **await self._options(),
        )
        self._loaded.pop(id(obj), None)

    async def rollback(self):
        self._new.clear()
        self._loaded.clear()
        if self._session is not None and self._session.in_transaction:
            await self._session.abort_transaction()

    def get_bind(self):
        return _MongoBind()

    async def close(self):
        try:
            await self.rollback()
        finally:
            if self._session is not None:
                await self._session.end_session()
                self._session = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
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
        cipher = CameraCredentialCipher.configured()
        mongo_url = self.settings.database.mongo_url
        client_kwargs: dict[str, Any] = {"serverSelectionTimeoutMS": 10000}
        if mongo_url.startswith("mongodb+srv://") or "tls=true" in mongo_url.lower() or "ssl=true" in mongo_url.lower():
            try:
                import certifi
                client_kwargs["tlsCAFile"] = certifi.where()
            except ImportError:
                pass
        self.client = AsyncIOMotorClient(mongo_url, **client_kwargs)
        self.engine = self.client
        self.mongo = self.client[self.settings.database.name]
        transactions = False
        if self.settings.environment != "testing":
            try:
                topology = await self.client.admin.command("hello")
                transactions = bool(topology.get("setName") or topology.get("msg") == "isdbgrid")
                if self.settings.environment == "production" and not transactions:
                    raise RuntimeError("Production MongoDB requires a replica set or sharded cluster for transactions")
                if not transactions:
                    logger.warning("Standalone MongoDB is running in development without transactional rollback")
                await self._ensure_indexes()
                if cipher:
                    await self._migrate_camera_credentials(cipher)
            except Exception:
                await self.close()
                raise
        self.async_session_maker = lambda: MongoSession(self.mongo, transactions=transactions, camera_cipher=cipher)
        logger.info("MongoDB connection initialized")

    async def _ensure_indexes(self):
        for table in Base.metadata.sorted_tables:
            collection = self.mongo[table.name]
            primary = tuple(column.key for column in table.primary_key.columns)
            await collection.create_index([(key, 1) for key in primary], unique=True)
            index_keys = {primary}
            for constraint in table.constraints:
                if isinstance(constraint, UniqueConstraint):
                    keys = tuple(column.key for column in constraint.columns)
                    await collection.create_index([(key, 1) for key in keys], unique=True, name=constraint.name)
                    index_keys.add(keys)
            for index in table.indexes:
                keys = tuple(column.key for column in index.columns)
                if keys not in index_keys:
                    await collection.create_index([(key, 1) for key in keys], unique=bool(index.unique), name=index.name)
                    index_keys.add(keys)
            if len(primary) == 1 and table.c[primary[0]].type.python_type is int:
                last = await collection.find_one(sort=[(primary[0], -1)], projection={primary[0]: 1})
                if last:
                    await self.mongo["_id_counters"].update_one(
                        {"_id": table.name}, {"$max": {"value": last[primary[0]]}}, upsert=True,
                    )

    async def _migrate_camera_credentials(self, cipher):
        for name, fields in CAMERA_SECRET_FIELDS.items():
            collection = self.mongo[name]
            async for doc in collection.find({}, projection={key: 1 for key in fields}):
                original = {}
                for key in fields:
                    value = doc.get(key)
                    if cipher.is_encrypted(value):
                        cipher.decrypt(value)
                    elif value:
                        original[key] = value
                if original:
                    await collection.update_one(
                        {"_id": doc["_id"], **original},
                        {"$set": {key: cipher.encrypt(value) for key, value in original.items()}},
                    )

    async def close(self) -> None:
        if self.client:
            self.client.close()
            self.client = None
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
