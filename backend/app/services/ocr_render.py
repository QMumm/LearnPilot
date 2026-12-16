"""Render one bounded page in a disposable process, outside the API process."""

import math
import sys


def main() -> int:
    if sys.platform == "linux":
        import resource

        # Cap native allocations including embedded image decoding, not just output pixels.
        limit = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
    import pypdfium2 as pdfium

    path, number, limit = sys.argv[1:]
    with pdfium.PdfDocument(path) as pdf:
        if len(pdf) > int(limit):
            return 3
        page = pdf[int(number) - 1]
        width, height = page.get_size()
        if not all(math.isfinite(edge) and edge > 0 for edge in (width, height)):
            return 4
        scale = min(3, 2400 / max(width, height))
        bitmap = page.render(scale=scale, grayscale=True)
        sys.stdout.buffer.write(bytes([len(pdf)]))
        bitmap.to_pil().save(sys.stdout.buffer, format="JPEG", quality=90)
        bitmap.close()
        page.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
