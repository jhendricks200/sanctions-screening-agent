"""Mongo client, collections, indexes."""
import certifi
from pymongo import ASCENDING, MongoClient

from app import config

_client = None


def client() -> MongoClient:
    global _client
    if _client is None:
        _client = MongoClient(
            config.MONGODB_URI,
            tz_aware=True,
            tlsCAFile=certifi.where(),
            serverSelectionTimeoutMS=10000,
        )
    return _client


def db():
    # The connection string has no default database, so name it explicitly.
    return client()[config.MONGODB_DB]


def sdn_entries():
    return db()["sdn_entries"]


def parties():
    return db()["parties"]


def payments():
    return db()["payments"]


def cases():
    return db()["cases"]


def audit():
    return db()["audit"]


def ensure_indexes() -> None:
    sdn_entries().create_index([("ent_num", ASCENDING)], unique=True)
    parties().create_index([("party_id", ASCENDING)], unique=True)
    payments().create_index([("payment_id", ASCENDING)], unique=True)
    payments().create_index([("status", ASCENDING)])
    cases().create_index([("case_id", ASCENDING)], unique=True)
    audit().create_index([("ts", ASCENDING)])
