"""Generowanie PDF raportu inspekcji (xhtml2pdf) - do pobrania i załącznika e-mail."""
import io
import os
import tempfile

from django.conf import settings
from django.template.loader import render_to_string
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from xhtml2pdf import pisa

# xhtml2pdf domyślnie umie tylko Helvetica/Times/Courier (WinAnsi - bez polskich
# znaków rozszerzonych: ą ć ę ł ń ś ź ż). Rejestrujemy DejaVu Sans (pełne pokrycie
# Unicode, licencja pozwala na redystrybucję, pliki w static/fonts/) bezpośrednio
# w reportlab. CSS @font-face z lokalną ścieżką zawodzi w xhtml2pdf na Windows
# (urlparse myli "C:" z prefiksem schematu URL) - obejście: rejestracja fontu
# w reportlab + podmiana wewnętrznej mapy nazw fontów xhtml2pdf, więc font
# jest dostępny od razu, bez przechodzenia przez CSS/URL. Rejestracja raz,
# przy imporcie modułu.
_FONTS_DIR = settings.BASE_DIR / "static" / "fonts"
try:
    pdfmetrics.registerFont(TTFont("DejaVuSans", str(_FONTS_DIR / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DejaVuSans-Bold", str(_FONTS_DIR / "DejaVuSans-Bold.ttf")))
    pdfmetrics.registerFontFamily(
        "DejaVuSans", normal="DejaVuSans", bold="DejaVuSans-Bold",
        italic="DejaVuSans", boldItalic="DejaVuSans-Bold",
    )
    import xhtml2pdf.default as _xhtml2pdf_default
    _xhtml2pdf_default.DEFAULT_FONT["dejavusans"] = "DejaVuSans"
    _xhtml2pdf_default.DEFAULT_FONT["dejavusans-bold"] = "DejaVuSans-Bold"
except Exception:  # noqa: BLE001 - brak fontu nie może uniemożliwić importu modułu
    pass


def _photo_is_valid(photo):
    """xhtml2pdf/PIL wywala cały dokument na pierwszym uszkodzonym pliku obrazu -
    pomijamy zdjęcia, których nie da się otworzyć, zamiast psuć cały raport."""
    try:
        from PIL import Image
        with Image.open(photo.image.path) as im:
            im.verify()
        return True
    except Exception:  # noqa: BLE001 - dowolny błąd odczytu obrazu ma być pominięty, nie wywalać PDF-a
        return False


# W raporcie zdjęcie ma ~90 px wysokości, więc pełna rozdzielczość z telefonu (kilka MB na zdjęcie)
# tylko puchnie PDF - a załącznik maila nie może przekroczyć limitu ACS (10 MB razem z base64).
PDF_PHOTO_MAX_SIDE = 600
PDF_PHOTO_QUALITY = 70


def _downscaled_photo(photo, tmp_dir):
    """Zapisuje zmniejszoną kopię zdjęcia (JPEG) w katalogu tymczasowym i zwraca jej ścieżkę;
    None, jeśli się nie da (wtedy zdjęcie jest pomijane)."""
    try:
        from PIL import Image, ImageOps
        with Image.open(photo.image.path) as im:
            im = ImageOps.exif_transpose(im)
            im.thumbnail((PDF_PHOTO_MAX_SIDE, PDF_PHOTO_MAX_SIDE))
            out = os.path.join(tmp_dir, f"p{photo.pk}.jpg")
            im.convert("RGB").save(out, "JPEG", quality=PDF_PHOTO_QUALITY, optimize=True)
        return out
    except Exception:  # noqa: BLE001 - uszkodzone/nieczytelne zdjęcie pomijamy, nie psujemy raportu
        return None


def render_inspection_pdf(inspection, section_results, nonconformities, app_link=""):
    """Zwraca bytes gotowego PDF-a raportu inspekcji, albo None jeśli generowanie się nie powiodło."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        from .report_mail import area_representative_ids
        area_rep_ids = area_representative_ids(inspection)
        nc_data = []
        for nc in nonconformities:
            photos = []
            for p in nc.photos.all():
                if not _photo_is_valid(p):
                    continue
                path = _downscaled_photo(p, tmp_dir)
                if path:
                    p.pdf_path = path
                    photos.append(p)
            # Osoba odpowiedzialna w raporcie tylko wtedy, gdy NIE jest przedstawicielem kontrolowanego obszaru.
            person = nc.responsible_person if nc.responsible_person_id else None
            show_person = person is not None and person.pk not in area_rep_ids
            nc_data.append({"nc": nc, "photos": photos, "person": person if show_person else None})
        html = render_to_string("audits/inspection_report_pdf.html", {
            "inspection": inspection,
            "section_results": section_results,
            "nc_data": nc_data,
            "app_link": app_link,
        })
        buf = io.BytesIO()
        status = pisa.CreatePDF(io.StringIO(html), dest=buf)
        if status.err:
            return None
        return buf.getvalue()
