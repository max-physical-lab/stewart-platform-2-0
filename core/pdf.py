"""A one-page PDF file: the catalog, the page tree, the page and its content stream, with the cross-reference table and trailer
written here. The caller gives the page's size and its content stream (PDF operators, bytes); numpy and stdlib only."""

from __future__ import annotations


def one_page_pdf(side_pt: float, content: bytes) -> bytes:
    """A square one-page PDF, side_pt points on a side, whose page is drawn by the PDF operators `content`."""
    s = f"{side_pt:.4f}"
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {s} {s}] /Contents 4 0 R /Resources << >> >>".encode(),
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content),
    ]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return bytes(out)
