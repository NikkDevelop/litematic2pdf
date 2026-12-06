"""Practical PDF protection and embedded attribution.

The PDF format has no irreversible "do not edit" switch.  Permissions are
advisory flags: a determined recipient can always re-save or rasterise the
visible pages.  This module implements the strongest practical standalone-PDF
option:

* AES-256 encryption with an empty *user* password (the file opens normally);
* a random per-file *owner* password that is never written to disk or logs;
* permissions that allow printing but deny editing, copying, annotating,
  form filling, assembling and text/graphics extraction;
* author, copyright and Patreon attribution in the Info dictionary and XMP.

The visible copyright line in the page footer is the durable part: metadata
can be stripped, while a visible line has to be removed deliberately.
"""
from __future__ import annotations

import os
import secrets
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as Perm

from . import AUTHOR, COPYRIGHT, PATREON

# PDF's legacy Info dictionary is not reliably Unicode.  Use an ASCII fallback
# there and put the exact string (with ©) into XMP and the visible footer.
COPYRIGHT_ASCII = f"Copyright (c) {AUTHOR}. Patreon: {PATREON}"

# Printing is intentionally allowed; everything that changes or copies the
# document is denied.  Accessibility extraction is also off because it would
# re-enable text copying.
_ALLOWED = Perm.PRINT | Perm.PRINT_TO_REPRESENTATION


def _xmp(title: str, copyright_text: str) -> bytes:
    """Minimal XMP packet with creator, title and rights.

    ``&#169;`` is used instead of a literal © so the packet stays valid even
    when an older PDF library re-encodes the stream.
    """
    safe_title = escape(title)
    safe_rights = escape(copyright_text, {"©": "&#169;"})
    # pypdf's XMP reader expects an XML document rooted at <x:xmpmeta>, so the
    # optional <?xpacket?> wrapper is omitted deliberately.
    packet = f'''<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:xmpRights="http://ns.adobe.com/xap/1.0/rights/"
    xmlns:pdf="http://ns.adobe.com/pdf/1.3/">
   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">{safe_title}</rdf:li></rdf:Alt></dc:title>
   <dc:creator><rdf:Seq><rdf:li>{escape(AUTHOR)}</rdf:li></rdf:Seq></dc:creator>
   <dc:rights><rdf:Alt><rdf:li xml:lang="x-default">{safe_rights}</rdf:li></rdf:Alt></dc:rights>
   <xmpRights:Marked>True</xmpRights:Marked>
   <pdf:Keywords>Minecraft, Litematica, build guide, PDF</pdf:Keywords>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>'''
    return packet.encode("utf-8")


def _metadata(reader: PdfReader, title: str) -> dict[str, str]:
    old = dict(reader.metadata or {})
    # Keep dates/producer, but replace attribution fields.  A non-Unicode
    # title in the old Info dictionary is normal for ReportLab output; use an
    # ASCII-safe form there and keep the exact title in XMP.
    safe_title = (title.replace("—", "-").replace("–", "-")
                  .replace("\ufffd", "-"))
    safe_title = safe_title.encode("ascii", "replace").decode("ascii")
    metadata = {
        "/Title": safe_title,
        "/Author": AUTHOR,
        "/Subject": COPYRIGHT_ASCII,
        "/Copyright": COPYRIGHT_ASCII,
        "/Keywords": ("Minecraft, Litematica, build guide, PDF; "
                      f"{COPYRIGHT_ASCII}"),
        "/Creator": f"{AUTHOR} / litematic2pdf",
    }
    for key in ("/Producer", "/CreationDate", "/ModDate", "/Trapped"):
        if old.get(key):
            metadata[key] = old[key]
    return metadata


def protect_pdf(path: str | Path, *, enabled: bool = True,
                title: str = "", copyright_text: str = COPYRIGHT) -> bool:
    """Encrypt *path* in place and embed author/copyright metadata.

    Returns ``True`` when the file was rewritten.  The operation is atomic:
    the protected PDF is written to a sibling temporary file and then replaces
    the original path.  If the PDF is open in a viewer on Windows, the final
    replace raises ``OSError`` (the CLI turns it into a readable message).
    """
    if not enabled:
        return False

    path = Path(path)
    reader = PdfReader(str(path))
    try:
        if reader.is_encrypted:
            # An already-protected PDF can still be opened with the empty user
            # password; do not silently double-encrypt it.
            reader.decrypt("")
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        writer.add_metadata(_metadata(reader, title or path.stem))
        writer.xmp_metadata = _xmp(title or path.stem, copyright_text)
        writer.encrypt(
            user_password="",                 # opens without a password
            owner_password=secrets.token_urlsafe(32),  # never stored
            algorithm="AES-256",
            permissions_flag=_ALLOWED,
        )
    finally:
        reader.close()

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{path.stem}-protected-", suffix=".pdf",
        dir=str(path.parent))
    os.close(fd)
    try:
        with open(tmp_name, "wb") as handle:
            writer.write(handle)
        writer.close()
        os.replace(tmp_name, path)
    except BaseException:
        writer.close()
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return True
