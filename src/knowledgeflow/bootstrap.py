"""Composition root: wires the core to its AWS adapters."""

from knowledgeflow.adapters.clients import dynamodb_client, s3_client, sqs_client
from knowledgeflow.adapters.dynamodb import DynamoJobRepository, DynamoRateLimiter
from knowledgeflow.adapters.s3 import S3ObjectStore
from knowledgeflow.adapters.sqs import SqsProcessingQueue
from knowledgeflow.config import Settings
from knowledgeflow.ports import JobRepository, ObjectStore, ProcessingQueue, RateLimiter
from knowledgeflow.services.processor import DocumentProcessor


def build_repository(settings: Settings) -> JobRepository:
    return DynamoJobRepository(dynamodb_client(settings), settings)


def build_rate_limiter(settings: Settings) -> RateLimiter:
    return DynamoRateLimiter(dynamodb_client(settings), settings)


def build_store(settings: Settings) -> ObjectStore:
    return S3ObjectStore(s3_client(settings), s3_client(settings, public=True), settings)


def build_queue(settings: Settings) -> ProcessingQueue:
    return SqsProcessingQueue(sqs_client(settings), settings)


def build_processor(settings: Settings) -> DocumentProcessor:
    return DocumentProcessor(build_repository(settings), build_store(settings), settings)
