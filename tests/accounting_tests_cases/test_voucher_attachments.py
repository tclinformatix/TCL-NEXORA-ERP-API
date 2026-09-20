"""
Voucher attachments: format validation, the five-file limit, maker-checker review, and the
rules on deleting evidence.
"""
import io
import shutil
import tempfile
import zipfile
from decimal import Decimal
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, override_settings

from accounting.cheque_management.models import ChequeDirection, ChequeLeafStatus
from accounting.cheque_management.utils.cheque_posting_service import ChequePostingService
from accounting.cheque_management.utils.cheque_service import ChequeService
from accounting.models import JournalEntry
from accounting.voucher_attachments.models import AttachmentStatus, VoucherAttachment
from accounting.voucher_attachments.services import VoucherAttachmentService
from accounting.voucher_attachments.validators import validate_attachment
from tests.bank_treasury.base import BankTreasuryBase, TODAY

PDF = b'%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n'
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 32


def pdf(name='bill.pdf', body=b''):
    return SimpleUploadedFile(name, PDF + body, content_type='application/pdf')


def xlsx(name='sheet.xlsx', macro=False):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as archive:
        archive.writestr('[Content_Types].xml', '<Types/>')
        archive.writestr('xl/workbook.xml', '<workbook/>')
        if macro:
            archive.writestr('xl/vbaProject.bin', b'\x00macro')
    return SimpleUploadedFile(name, buf.getvalue())


class AttachmentFormatTests(SimpleTestCase):

    def test_real_files_are_described_by_their_bytes(self):
        meta = validate_attachment(pdf())
        self.assertEqual((meta['file_kind'], meta['content_type']), ('pdf', 'application/pdf'))
        self.assertEqual(validate_attachment(SimpleUploadedFile('a.PNG', PNG))['file_kind'], 'image')
        self.assertEqual(validate_attachment(xlsx())['file_kind'], 'spreadsheet')
        self.assertEqual(validate_attachment(SimpleUploadedFile('a.csv', b'a,b\n1,2\n'))['file_kind'], 'spreadsheet')

    def test_a_renamed_executable_is_refused(self):
        with self.assertRaisesMessage(ValidationError, 'does not look like a real PDF'):
            validate_attachment(SimpleUploadedFile('invoice.pdf', b'MZ\x90\x00' + b'\x00' * 64))

    def test_disallowed_types_macros_and_binary_text_are_refused(self):
        with self.assertRaisesMessage(ValidationError, 'not an allowed file type'):
            validate_attachment(SimpleUploadedFile('run.exe', b'MZ'))
        with self.assertRaisesMessage(ValidationError, 'not an allowed file type'):
            validate_attachment(SimpleUploadedFile('book.xlsm', b'PK\x03\x04'))
        with self.assertRaisesMessage(ValidationError, 'contains macros'):
            validate_attachment(xlsx(macro=True))
        with self.assertRaisesMessage(ValidationError, 'does not look like a real TXT'):
            validate_attachment(SimpleUploadedFile('note.txt', b'abc\x00def'))

    def test_size_limits(self):
        with self.assertRaisesMessage(ValidationError, 'is empty'):
            validate_attachment(SimpleUploadedFile('a.pdf', b''))
        with self.assertRaisesMessage(ValidationError, 'the limit is 10 MB'):
            validate_attachment(pdf(body=b'0' * (10 * 1024 * 1024)))


class AttachmentServiceTests(BankTreasuryBase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media = tempfile.mkdtemp()
        cls._media_override = override_settings(MEDIA_ROOT=cls._media)
        cls._media_override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._media_override.disable()
        shutil.rmtree(cls._media, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        leaf = self.cheque_book.leaves.filter(status=ChequeLeafStatus.AVAILABLE).first()
        cheque = ChequeService().create_cheque({
            'direction': ChequeDirection.ISSUED, 'company': str(self.company.pk),
            'project': str(self.project.pk), 'cost_center': str(self.cost_center.pk),
            'account': str(self.ap.pk), 'journal_type': str(self.cheque_journal.pk),
            'bank_account': str(self.bank_account.pk), 'cheque_book': str(self.cheque_book.pk),
            'cheque_leaf': str(leaf.pk), 'cheque_number': f'ATT-{leaf.pk}', 'amount': '100.000',
            'cheque_date': TODAY.isoformat()})
        self.entry = ChequePostingService()._build_and_post(cheque, [
            {'account': self.ap, 'debit': Decimal('100'), 'cost_center': self.cost_center},
            {'account': self.bank_cash, 'credit': Decimal('100'), 'cost_center': self.cost_center},
        ], 'Voucher with evidence', 'ATTTEST')

    def as_user(self, user_id):
        service = VoucherAttachmentService(SimpleNamespace(user=None, META={}))
        service.user_id, service.user_name = user_id, f'User {user_id}'
        return service

    def test_at_most_five_per_voucher(self):
        maker = self.as_user('E1')
        maker.upload(self.entry, [pdf(f'{i}.pdf', body=bytes([i])) for i in range(4)])
        with self.assertRaisesMessage(ValidationError, '1 more can be added'):
            maker.upload(self.entry, [pdf('a.pdf', b'a'), pdf('b.pdf', b'b')])
        maker.upload(self.entry, [pdf('5.pdf', b'5')])
        with self.assertRaisesMessage(ValidationError, 'at most 5'):
            maker.upload(self.entry, [pdf('6.pdf', b'6')])
        self.assertEqual(self.entry.attachments.count(), 5)

    def test_the_same_document_is_not_attached_twice(self):
        maker = self.as_user('E1')
        maker.upload(self.entry, [pdf('bill.pdf')])
        with self.assertRaisesMessage(ValidationError, 'already attached'):
            maker.upload(self.entry, [pdf('bill-copy.pdf')])

    def test_review_is_maker_checker_and_approved_evidence_stays(self):
        [attachment] = self.as_user('E1').upload(self.entry, [pdf()])
        with self.assertRaisesMessage(ValidationError, 'someone other than its uploader'):
            self.as_user('E1').approve(attachment)

        self.as_user('E2').approve(attachment, 'Matches the bank advice')
        attachment.refresh_from_db()
        self.assertEqual((attachment.status, attachment.reviewed_by_id), (AttachmentStatus.APPROVED, 'E2'))
        with self.assertRaisesMessage(ValidationError, 'cannot be deleted'):
            self.as_user('E1').delete(attachment)

    def test_a_rejection_needs_a_reason_and_frees_the_slot_once_deleted(self):
        [attachment] = self.as_user('E1').upload(self.entry, [pdf()])
        with self.assertRaisesMessage(ValidationError, 'why'):
            self.as_user('E2').reject(attachment, '  ')
        self.as_user('E2').reject(attachment, 'Wrong supplier')
        stored = attachment.file.name
        storage = attachment.file.storage
        with self.captureOnCommitCallbacks(execute=True):
            self.as_user('E1').delete(attachment)
        self.assertFalse(VoucherAttachment.objects.filter(pk=attachment.pk).exists())
        self.assertFalse(storage.exists(stored))

    def test_a_closed_voucher_takes_no_new_files(self):
        JournalEntry.objects.filter(pk=self.entry.pk).update(status='ARCHIVED')
        self.entry.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, 'archived'):
            self.as_user('E1').upload(self.entry, [pdf()])
