"""Linux dry-run for tests. All receipts are simulated in memory."""
from collections import Counter
from decimal import Decimal

from .base import BusinessRejected, Receipt, Retryable


class MockKingdee:
    def __init__(self, scenarios):
        self.scenarios = scenarios
        self.preparations = Counter()
        self.submissions = Counter()
        self.receipts = {}

    def prepare(self, voucher):
        number = voucher.number
        self.preparations[number] += 1
        scenario = self.scenarios.get(number)
        if scenario == 'popup' and self.preparations[number] == 1:
            raise Retryable('popup_timeout')
        if scenario == 'network' and self.preparations[number] <= 2:
            raise Retryable('network_timeout')
        if scenario == 'refused':
            raise BusinessRejected('period_closed')

    def submit(self, voucher):
        number, amount = voucher.number, voucher.amount
        self.submissions[number] += 1
        scenario = self.scenarios.get(number)
        if scenario == 'wrong_amount':
            amount += Decimal('0.01')
        reported = 'V-9999' if scenario == 'wrong_number' else number
        self.receipts[number] = Receipt(reported, amount)

    def read_back(self, voucher):
        return self.receipts[voucher.number]
