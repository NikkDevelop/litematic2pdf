"""litematic2pdf — layer-by-layer PDF build guides from Litematica schematics."""

# Default watermark / corner signature text.
BRAND = "Sake"

# Attribution embedded in every generated PDF: visible footer and cover line,
# document metadata and XMP.  Change these four values to rebrand the output
# without touching the rendering code.
AUTHOR = "Sake"
PATREON = "patreon.com/Sake0_o"
COPYRIGHT = f"Copyright © {AUTHOR}. Patreon: {PATREON}"

# Short "brand · tool" line printed in the page footer.
FOOTER_BRAND = f"{AUTHOR} · litematic2pdf"

__version__ = "1.1.0"
