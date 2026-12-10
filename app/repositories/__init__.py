"""Repository layer supporting Google Firestore with an in-memory fallback."""

from app.repositories.base import DataRepository
from app.repositories.firestore import FirestoreRepository
from app.repositories.memory import InMemoryRepository

__all__ = ["DataRepository", "FirestoreRepository", "InMemoryRepository"]
