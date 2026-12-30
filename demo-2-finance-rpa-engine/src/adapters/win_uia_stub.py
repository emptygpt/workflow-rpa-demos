"""Windows + Kingdee integration contract only, pending remote testing.

Use the client's recording and test account to implement LiberRPA/UIA
controls and an OpenCV/OCR fallback. No live desktop actions are included.
"""
from .base import Receipt, Voucher


class WindowsUIA:
    def locate(self, control: str):
        raise NotImplementedError('Map control identifiers in the remote test environment')

    def wait_ready(self, control, seconds: float) -> None:
        raise NotImplementedError('Wait for a known window or classify the dialog')

    def fill_and_check_ocr(self, form, voucher: Voucher) -> None:
        raise NotImplementedError('Fill fields and compare the preview against the voucher')

    def prepare(self, voucher: Voucher) -> None:
        form = self.locate('voucher_form')
        self.wait_ready(form, 5)
        self.fill_and_check_ocr(form, voucher)

    def submit(self, voucher: Voucher) -> None:
        raise NotImplementedError('Trigger one save after successful preview checks')

    def read_back(self, voucher: Voucher) -> Receipt:
        raise NotImplementedError('Query the test ledger and read UIA or OCR fields')
