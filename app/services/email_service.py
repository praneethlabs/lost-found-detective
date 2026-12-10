"""Pluggable email notification interface with default mock implementation."""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List

logger = logging.getLogger(__name__)


@dataclass
class DispatchedEmail:
    """Record of an email sent via the notifier."""

    recipient: str
    subject: str
    body: str


class EmailNotifier(ABC):
    """Abstract interface for transactional email delivery."""

    @abstractmethod
    async def send_email(self, recipient: str, subject: str, body: str) -> bool:
        """Send an email and return True on success."""


class MockEmailNotifier(EmailNotifier):
    """Default in-memory email notifier for local runs, demos, and tests."""

    def __init__(self) -> None:
        self.sent_emails: List[DispatchedEmail] = []

    async def send_email(self, recipient: str, subject: str, body: str) -> bool:
        self.sent_emails.append(DispatchedEmail(recipient=recipient, subject=subject, body=body))
        logger.info("[MockEmailNotifier] To=%s | Subject=%s", recipient, subject)
        return True
