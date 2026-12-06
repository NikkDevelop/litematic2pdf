"""PDF protection: AES-256 permissions, empty user password, attribution."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pypdf import PdfReader  # noqa: E402
from pypdf.constants import UserAccessPermissions as Perm  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

from litematic2pdf.protection import COPYRIGHT_ASCII, protect_pdf  # noqa: E402


def _sample_pdf(path: Path) -> None:
    pdf = canvas.Canvas(str(path))
    pdf.drawString(72, 720, "Hello from the protected guide")
    pdf.save()


class ProtectionTests(unittest.TestCase):
    def test_aes_encryption_denies_editing_and_copying(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guide.pdf"
            _sample_pdf(path)
            self.assertTrue(protect_pdf(path, title="Test Guide"))

            reader = PdfReader(str(path))
            self.assertTrue(reader.is_encrypted)
            self.assertTrue(reader.decrypt(""))
            permissions = reader.user_access_permissions
            self.assertTrue(permissions & Perm.PRINT)
            self.assertFalse(permissions & Perm.MODIFY)
            self.assertFalse(permissions & Perm.EXTRACT)
            self.assertFalse(permissions & Perm.EXTRACT_TEXT_AND_GRAPHICS)
            self.assertFalse(permissions & Perm.ADD_OR_MODIFY)
            self.assertFalse(permissions & Perm.FILL_FORM_FIELDS)
            self.assertFalse(permissions & Perm.ASSEMBLE_DOC)

    def test_author_and_copyright_are_embedded(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guide.pdf"
            _sample_pdf(path)
            protect_pdf(path, title="Test Guide")

            reader = PdfReader(str(path))
            reader.decrypt("")
            self.assertEqual(reader.metadata.author, "Sake")
            self.assertEqual(reader.metadata.subject, COPYRIGHT_ASCII)
            self.assertEqual(reader.metadata.get("/Copyright"), COPYRIGHT_ASCII)
            self.assertIn("patreon.com/Sake0_o", reader.metadata.keywords)

            text = reader.pages[0].extract_text()
            self.assertIn("Hello from the protected guide", text)

            # pypdf's lazy XMP stream reader is unreliable for encrypted
            # streams; verify the same packet with MuPDF when available.
            try:
                import pymupdf as fitz
            except ImportError:
                return
            doc = fitz.open(str(path))
            try:
                xmp = doc.get_xml_metadata()
                self.assertIn("dc:rights", xmp)
                self.assertIn("&#169;", xmp)
                self.assertIn("Patreon: patreon.com/Sake0_o", xmp)
            finally:
                doc.close()

    def test_no_lock_leaves_pdf_editable(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guide.pdf"
            _sample_pdf(path)
            self.assertFalse(protect_pdf(path, enabled=False))
            reader = PdfReader(str(path))
            self.assertFalse(reader.is_encrypted)
            self.assertIn("Hello from the protected guide",
                          reader.pages[0].extract_text())

    def test_protected_file_has_no_temporary_sibling(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guide.pdf"
            _sample_pdf(path)
            protect_pdf(path)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             ["guide.pdf"])


if __name__ == "__main__":
    unittest.main()
