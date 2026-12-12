"""Mail behind a provider interface (like the calendar).

No mail account is connected yet, so `NullMail` refuses to send with a clear
message. A Gmail or Outlook provider will implement `MailProvider` later and be
returned by `get_mail`; nothing else changes. Sending is always a tier-2 action
(approval first), so connecting a provider cannot make AURA send on its own.
"""
from typing import Any, Dict, Protocol

from sqlmodel import Session

from ..models import Draft


class NotConfigured(RuntimeError):
    pass


class MailProvider(Protocol):
    def send(self, draft: Draft) -> Dict[str, Any]: ...


class NullMail:
    def send(self, draft: Draft) -> Dict[str, Any]:
        raise NotConfigured("No mail account is connected yet, so nothing was sent. The draft is kept.")


def get_mail(db: Session) -> MailProvider:
    return NullMail()
