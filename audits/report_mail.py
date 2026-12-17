"""Budowanie maila z raportem inspekcji: adresaci, temat, treść (do edycji przed wysyłką) i nazwa PDF.

Treść jest szablonem w stylu dotychczasowych maili z raportów (krótki, ciepły komentarz
z listą punktów: co dobrze / co do poprawy, prośba o uzupełnienie NC). Nie używa żadnych
danych osobowych poza imieniem inspektora w podpisie."""
import re

from accounts.models import ROLE_DEPARTMENTS, Department, ReportCcPool, Role, User
from django.db.models import Q
from django.utils import timezone

from .forms import derive_department
from .templatetags.audit_extras import bulletlines

# Nazwa obszaru w mianowniku (nazwa pliku) i w miejscowniku (treść maila: "w obszarze ...").
AREA_NAME = {
    Department.WCE: "Produkcja", Department.WPP: "Pakownia", Department.KONF: "Miksowanie",
    Department.WLS: "Magazyn", Department.WED: "DT",
}
AREA_LOCATIVE = {
    Department.WCE: "Produkcji", Department.WPP: "Pakowni", Department.KONF: "Miksowania",
    Department.WLS: "Magazynu", Department.WED: "Działu Technicznego",
}


# Zdanie o niezgodnościach - za każdym razem takie samo, niezależnie od liczby NC w inspekcji.
NC_DEADLINE_SENTENCE = (
    "NC wpisane do arkusza niezgodności – proszę o podjęcie i udokumentowanie działań bez zbędnej zwłoki, "
    "czyli max do końca najbliższej \"trójki\" drugich zmian, po uzupełnieniu proszę o info, że dane są uzupełnione."
)


def _department(inspection):
    return derive_department(inspection.template.area_code, inspection.area_detail)


def report_pdf_filename(inspection):
    """GMP-GHP_obszar_zmiana_dataInspekcji.pdf (ukośnik z "GMP/GHP" jest niedozwolony w nazwie pliku)."""
    area = AREA_NAME.get(_department(inspection), "obszar")
    shift = re.sub(r"[^0-9A-Za-z]", "", str(inspection.shift or "")) or "ND"
    day = timezone.localtime(inspection.inspected_at).strftime("%d.%m.%Y")
    return f"GMP-GHP_{area}_{shift}_{day}.pdf"


def _unique(addresses):
    seen, result = set(), []
    for a in addresses:
        a = (a or "").strip()
        if a and a.lower() not in seen:
            seen.add(a.lower())
            result.append(a)
    return result


def area_shift_users(inspection):
    """Aktywne osoby z tą samą zmianą ORAZ z działu inspekcji (rola działowa pasująca do obszaru albo
    Dział na koncie) - nie osoby z innych działów (np. Logistyka przy inspekcji Produkcji), choć mają
    tę samą literę zmiany. Obszary bez zmian (n/d) - nikt."""
    shift = str(inspection.shift or "")
    if not shift or shift.lower() in ("n/d", "nd"):
        return User.objects.none()
    dept = _department(inspection)
    dept_roles = [role for role, depts in ROLE_DEPARTMENTS.items() if dept in depts]
    return (
        User.objects.filter(shift=shift, is_active=True)
        .filter(Q(role__in=dept_roles) | Q(department=dept)).order_by("last_name", "first_name")
    )


def area_representative_ids(inspection):
    """Id osób uznawanych za przedstawicieli kontrolowanego obszaru: wybrani w inspekcji, osoby z tej zmiany
    i z działu inspekcji oraz rola „Użytkownik obszaru”. Do nich w raporcie PDF nie dopisujemy osoby przy NC."""
    ids = set(inspection.area_representatives.values_list("pk", flat=True))
    ids |= set(area_shift_users(inspection).values_list("pk", flat=True))
    ids |= set(User.objects.filter(role=Role.UZYTKOWNIK_OBSZARU).values_list("pk", flat=True))
    return ids


def report_recipients(inspection):
    """(do, dw): DO = inspektor + przedstawiciele obszaru z tej zmiany (pole „Wybrani” w inspekcji)
    + osoby odpowiedzialne za niezgodności z tej inspekcji; DW = pula adresów obszaru ze strony
    Użytkownicy (bez powtórzeń z DO). Adresy tylko aktywnych osób, które mają wpisany e-mail."""
    to = [inspection.inspector.email]
    to += [u.email for u in area_shift_users(inspection)]
    to += [u.email for u in inspection.area_representatives.filter(is_active=True)]
    for nc in inspection.nonconformities.select_related("responsible_person"):
        if nc.responsible_person_id and nc.responsible_person.is_active:
            to.append(nc.responsible_person.email)
    to = _unique(to)
    cc = [a for a in _unique(ReportCcPool.emails_for_department(_department(inspection)))
          if a.lower() not in {t.lower() for t in to}]
    return to, cc


def _bullets(text):
    return [f"* {line}" for line in bulletlines(text)]


def build_report_mail(inspection, summary_good=None, summary_to_fix=None, comment=None):
    """Zwraca dict {to, cc, subject, body}. Podsumowanie można podać z formularza (jeszcze niezapisane)."""
    good = inspection.summary_good if summary_good is None else summary_good
    to_fix = inspection.summary_to_fix if summary_to_fix is None else summary_to_fix
    note = inspection.comment if comment is None else comment

    dept = _department(inspection)
    area = AREA_LOCATIVE.get(dept, inspection.area_detail or inspection.template.get_area_code_display())
    day = timezone.localtime(inspection.inspected_at).strftime("%d.%m.%Y")
    percent = inspection.result_percent

    where = f"w obszarze {area}"
    shift = str(inspection.shift or "")
    if shift and shift.lower() not in ("n/d", "nd"):
        where += f" na zmianie {shift}"

    lines = ["Hej,", f"W załączeniu raport z inspekcji GMP/GHP zrealizowanej {where} w dniu {day}.", ""]
    if percent is not None:
        smile = "😊" if percent >= 75 else ("🙂" if percent >= 60 else "☹")
        lines += [f"Wynik – {percent}% {smile}", ""]

    comments = _bullets(good) + _bullets(to_fix)
    if comments:
        lines += ["Krótki komentarz:", ""] + [
            *[f"* Na plus – {b[2:]}" for b in _bullets(good)],
            *[f"* Do poprawy – {b[2:]}" for b in _bullets(to_fix)],
        ] + [""]
    if note:
        lines += [note.strip(), ""]
    lines += [NC_DEADLINE_SENTENCE, ""]
    lines += ["W przypadku pytań – zapraszam 😊", "", "Pzdr,", inspection.inspector.first_name or str(inspection.inspector)]

    to, cc = report_recipients(inspection)
    subject = f"Raport z inspekcji GMP/GHP – {AREA_NAME.get(dept, '')} – {day}".replace(" –  –", " –")
    return {"to": to, "cc": cc, "subject": subject, "body": "\n".join(lines)}
