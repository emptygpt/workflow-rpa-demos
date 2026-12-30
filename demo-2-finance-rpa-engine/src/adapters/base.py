from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol


class Retryable(Exception):
    """Only safe before submission, or during a read-only lookup."""


class BusinessRejected(Exception):
    """The application explicitly confirmed that nothing was posted."""


@dataclass(frozen=True)
class Voucher:
    number: str
    date: date
    amount: Decimal
    tax_id: str
    customer: str
    category: str


@dataclass(frozen=True)
class Receipt:
    number: str
    amount: Decimal


class Adapter(Protocol):
    def prepare(self, voucher: Voucher) -> None:
        """Locate the form, fill it and check the preview without saving."""
        ...

    def submit(self, voucher: Voucher) -> None:
        """Perform exactly one save action."""
        ...

    def read_back(self, voucher: Voucher) -> Receipt:
        """Read the recorded number and amount without changing the form."""
        ...
