"""
Podpowiedzi opisu niezgodności na bazie zdjęcia (Azure OpenAI, model GPT-4o).

Wymaga skonfigurowania zmiennych środowiskowych (patrz settings.py):
    AZURE_OPENAI_ENDPOINT      - np. https://<twoj-zasob>.openai.azure.com/
    AZURE_OPENAI_KEY       - klucz zasobu Azure OpenAI
    AZURE_OPENAI_DEPLOYMENT    - nazwa wdrożenia modelu (np. "gpt-4o")
    AZURE_OPENAI_API_VERSION   - domyślnie "2024-08-01-preview"

Jeśli te wartości nie są ustawione, funkcja zwraca available=False i UI
po prostu nie pokazuje podpowiedzi - reszta aplikacji działa normalnie.
"""
import base64
import re

from django.conf import settings

try:
    from openai import AzureOpenAI
except ImportError:  # pragma: no cover
    AzureOpenAI = None

# Domyślny timeout klienta openai to 600s - dokładnie tyle, ile wynosi limit
# gunicorna (--timeout 600 w startup.sh). Gdy Azure OpenAI zwalnia/wisi, oba
# limity trafiają niemal jednocześnie i gunicorn zabija JEDYNEGO workera,
# przez co CAŁA aplikacja jest niedostępna aż do restartu. Krótszy, jawny
# timeout sprawia, że nieudane zapytanie AI kończy się czytelnym błędem
# zamiast wywalać cały serwer.
REQUEST_TIMEOUT_SECONDS = 45.0

PROMPT_TEMPLATE = """Jesteś asystentem inspektora GMP/GHP w zakładzie produkcji spożywczej.
Inspektor jest właśnie przy tym punkcie checklisty:
Sekcja: {section_name}
Podsekcja: {subsection_name}
Punkt {item_number}: {item_description}

Zadanie:
1. Oceń, czy to, co widać na zdjęciu, tematycznie pasuje do TEGO punktu checklisty powyżej.
2. Jeśli PASUJE: zaproponuj krótki, konkretny opis niezgodności (1-3 zdania po polsku, w stylu
   inspekcyjnym: co i gdzie jest niezgodne). Nie wymyślaj lokalizacji, których nie widać na zdjęciu -
   jeśli nie jesteś w stanie jej określić, opisz tylko charakter niezgodności.
3. Jeśli NIE PASUJE (zdjęcie wyraźnie dotyczy innego tematu niż ten punkt) - i tak zaproponuj
   opis tego, co widać, ale DODATKOWO w polu NIEDOPASOWANIE wskaż najlepiej pasujący punkt
   z pełnej listy checklisty poniżej (podaj DOKŁADNIE jego KOD z listy, np. P123) i krótko uzasadnij.
   Jeśli aktualny punkt pasuje najlepiej, wpisz "brak".

Pełna lista punktów checklisty (KOD: [zakres] numer treść) - numery punktów powtarzają się w różnych
zakresach, dlatego wskazuj punkt WYŁĄCZNIE kodem. Użyj jej tylko do wskazania kodu przy niedopasowaniu,
nie cytuj jej w opisie:
{all_points}

Przykłady wcześniejszych opisów niezgodności dla TEGO punktu (dla stylu/kontekstu, nie
kopiuj ich treści dosłownie):
{examples}

Odpowiedz WYŁĄCZNIE w formacie:
OPIS: <opis niezgodności, 1-3 zdania>
NIEDOPASOWANIE: <"brak" albo "KOD_PUNKTU: krótkie uzasadnienie po polsku", np. "P123: zdjęcie pokazuje ...">
Bez dodatkowych komentarzy, nagłówków ani markdown."""


def _is_configured():
    return bool(
        AzureOpenAI
        and settings.AZURE_OPENAI_ENDPOINT
        and settings.AZURE_OPENAI_KEY
        and settings.AZURE_OPENAI_DEPLOYMENT
    )


def suggest_nc_description(photo=None, past_examples=None, item=None, all_points=None):
    """Zwraca dict {available, suggestion, mismatch_point, mismatch_reason, error}.
    Nigdy nie podnosi wyjątku.

    item - ChecklistItem, punkt przy którym inspektor jest w danym momencie (do zbudowania
    kontekstu sekcja/podsekcja/treść punktu).
    all_points - lista (numer, opis) wszystkich punktów tego szablonu checklisty, do
    wskazania niedopasowania."""
    if not _is_configured():
        return {"available": False, "suggestion": None, "mismatch_point": None,
                "mismatch_reason": None, "error": "Azure OpenAI nie jest skonfigurowane."}
    if not photo:
        return {"available": True, "suggestion": None, "mismatch_point": None,
                "mismatch_reason": None, "error": "Brak zdjęcia."}

    try:
        client = AzureOpenAI(
            azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
            api_key=settings.AZURE_OPENAI_KEY,
            api_version=settings.AZURE_OPENAI_API_VERSION,
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=1,
        )
        image_b64 = base64.b64encode(photo.read()).decode("utf-8")
        examples_text = "\n".join(f"- {e}" for e in (past_examples or [])) or "(brak wcześniejszych przykładów)"

        if item is not None:
            section_name = f"{item.subsection.section.label}. {item.subsection.section.name}"
            subsection_name = f"{item.subsection.number}. {item.subsection.name}"
            item_number, item_description = item.number, item.description
        else:
            section_name = subsection_name = "(nieznana)"
            item_number, item_description = "?", "(brak danych o punkcie)"

        points_text = "\n".join(f"- {num}: {desc}" for num, desc in (all_points or [])) or "(brak danych)"

        prompt = PROMPT_TEMPLATE.format(
            section_name=section_name, subsection_name=subsection_name,
            item_number=item_number, item_description=item_description,
            all_points=points_text, examples=examples_text,
        )

        response = client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
                    ],
                }
            ],
            max_tokens=300,
            temperature=0.4,
        )
        text = response.choices[0].message.content.strip()

        suggestion, mismatch_point, mismatch_reason = None, None, None
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.upper().startswith("OPIS:"):
                suggestion = line.split(":", 1)[1].strip() or None
            elif line.upper().startswith("NIEDOPASOWANIE:"):
                value = line.split(":", 1)[1].strip()
                if value and value.lower() not in ("brak", "brak.", "-"):
                    parts = value.split(":", 1)
                    mismatch_point = parts[0].strip()
                    mismatch_reason = parts[1].strip() if len(parts) > 1 else ""

        if suggestion is None and mismatch_point is None:
            # model nie trzymał się formatu - potraktuj całość jako opis
            suggestion = text

        return {
            "available": True, "suggestion": suggestion,
            "mismatch_point": mismatch_point, "mismatch_reason": mismatch_reason, "error": None,
        }
    except Exception as exc:  # noqa: BLE001 - podpowiedź AI nie może wywalić formularza
        return {"available": True, "suggestion": None, "mismatch_point": None,
                "mismatch_reason": None, "error": str(exc)}


STYLE_HINT = (
    "Styl: jak krótki komentarz inspektora w mailu do zespołu - życzliwy, rzeczowy, konkretny, "
    "po polsku, bez emotikon, bez wyrażeń w stylu raportu urzędowego."
)

POSITIVE_PROMPT_TEMPLATE = """Jesteś asystentem inspektora GMP/GHP w zakładzie produkcji spożywczej.
Podczas inspekcji {ok_count} z {total_count} punktów checklisty było zgodnych (bez niezgodności).
Napisz 2-3 krótkie, konkretne, pozytywne zdania podsumowujące ten dobry wynik i ogólne wrażenie
porządku - bez wymieniania konkretnych niezgodności (nie znasz ich treści, nie wspominaj o nich).
{style}

Odpowiedz WYŁĄCZNIE w formacie wypunktowanym, każdy punkt w osobnej linii zaczynającej się
od "* ", bez dodatkowych komentarzy, nagłówków ani markdown poza gwiazdkami punktów."""

ALL_OK_PROMPT_TEMPLATE = """Jesteś asystentem inspektora GMP/GHP w zakładzie produkcji spożywczej.
Podczas inspekcji WSZYSTKIE {total_count} punktów checklisty było zgodnych - nie stwierdzono żadnej niezgodności.
Napisz 2-3 krótkie, ciepłe i konkretne punkty z gratulacjami dla zespołu: obszar w bardzo dobrym stanie
higienicznym i porządkowym, pracownicy przestrzegają zasad, zachęta do utrzymania poziomu ("tak trzymać").
Nie wymyślaj szczegółów, których nie znasz (konkretnych maszyn, pomieszczeń, osób).
{style}

Odpowiedz WYŁĄCZNIE w formacie wypunktowanym, każdy punkt w osobnej linii zaczynającej się
od "* ", bez dodatkowych komentarzy, nagłówków ani markdown poza gwiazdkami punktów."""

IMPROVEMENT_PROMPT_TEMPLATE = """Jesteś asystentem inspektora GMP/GHP w zakładzie produkcji spożywczej.
Poniżej lista niezgodności znalezionych podczas inspekcji (tylko numer punktu checklisty i opis -
bez nazwisk, działów ani lokalizacji). Napisz rzeczowe, konstruktywne podsumowanie tego, co wymaga
poprawy - bez oskarżycielskiego tonu, w 2-4 krótkich punktach (możesz grupować podobne niezgodności).
{style}

Znalezione niezgodności (punkt - opis):
{items}

Odpowiedz WYŁĄCZNIE w formacie wypunktowanym, każdy punkt w osobnej linii zaczynającej się
od "* ", bez dodatkowych komentarzy, nagłówków ani markdown poza gwiazdkami punktów."""


def _parse_bullets(text):
    lines = []
    for raw_line in text.strip().splitlines():
        line = raw_line.strip()
        if not line:
            continue
        line = re.sub(r"^[-•*]\s*", "", line)
        lines.append(f"* {line}")
    return lines


def suggest_inspection_summary(nc_points, ok_count, total_count):
    """Generuje propozycję podsumowania inspekcji (metoda hamburgera) na bazie
    ZANONIMIZOWANYCH danych - nc_points to lista (punkt_checklisty, opis), bez
    nazwisk, działów ani lokalizacji. Zwraca dict {available, summary_good,
    summary_to_fix, error}. Nigdy nie podnosi wyjątku.

    Pozytywy i niezgodności są dwoma NIEZALEŻNYMI zapytaniami do modelu (a nie
    jedną odpowiedzią dzieloną na sekcje po nagłówku) - eliminuje to ryzyko, że
    model niedokładnie odtworzy nagłówek sekcji i niezgodności "wylądują" w
    części z pozytywami (albo odwrotnie). Liczba OK/wszystkich punktów jest
    zawsze dopisywana wprost przez kod, nie generowana przez model - model nie
    może jej pomylić."""
    if not _is_configured():
        return {"available": False, "summary_good": None, "summary_to_fix": None,
                "error": "Azure OpenAI nie jest skonfigurowane."}

    try:
        client = AzureOpenAI(
            azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
            api_key=settings.AZURE_OPENAI_KEY,
            api_version=settings.AZURE_OPENAI_API_VERSION,
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=1,
        )

        if not nc_points:
            # Brak niezgodności = wszystko w porządku: podsumowanie pozytywne, a nie błąd "brak danych".
            response = client.chat.completions.create(
                model=settings.AZURE_OPENAI_DEPLOYMENT,
                messages=[{
                    "role": "user",
                    "content": ALL_OK_PROMPT_TEMPLATE.format(total_count=total_count, style=STYLE_HINT),
                }],
                max_tokens=250,
                temperature=0.4,
            )
            good_lines = [f"* Wszystkie {total_count} punktów checklisty zgodne - nie stwierdzono niezgodności."]
            good_lines += _parse_bullets(response.choices[0].message.content)
            return {
                "available": True, "summary_good": "\n".join(good_lines),
                "summary_to_fix": "* Brak niezgodności - nie ma elementów wymagających poprawy.", "error": None,
            }

        good_lines = [f"* {ok_count} z {total_count} punktów checklisty bez niezgodności."]
        good_response = client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT,
            messages=[{
                "role": "user",
                "content": POSITIVE_PROMPT_TEMPLATE.format(ok_count=ok_count, total_count=total_count, style=STYLE_HINT),
            }],
            max_tokens=200,
            temperature=0.4,
        )
        good_lines += _parse_bullets(good_response.choices[0].message.content)

        items_text = "\n".join(f"- {label or 'Brak punktu odniesienia'}: {desc}" for label, desc in nc_points)
        fix_response = client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT,
            messages=[{
                "role": "user",
                "content": IMPROVEMENT_PROMPT_TEMPLATE.format(items=items_text, style=STYLE_HINT),
            }],
            max_tokens=300,
            temperature=0.4,
        )
        fix_lines = _parse_bullets(fix_response.choices[0].message.content)

        summary_good = "\n".join(good_lines) or None
        summary_to_fix = "\n".join(fix_lines) or None
        return {"available": True, "summary_good": summary_good, "summary_to_fix": summary_to_fix, "error": None}
    except Exception as exc:  # noqa: BLE001 - podpowiedź AI nie może wywalić formularza
        return {"available": True, "summary_good": None, "summary_to_fix": None, "error": str(exc)}


ACTIONS_PROMPT_TEMPLATE = """Jesteś asystentem w zakładzie produkcji spożywczej (GMP/GHP).
Osoba odpowiedzialna dołączyła zdjęcia jako dowód podjętych działań w sprawie niezgodności.

Opis niezgodności: {description}
Lokalizacja: {location}

Na podstawie zdjęć opisz po polsku, CO ZOSTAŁO ZROBIONE (stan po naprawie/sprzątaniu/usunięciu
problemu). Opisuj tylko to, co faktycznie widać - nie wymyślaj przyczyn, dat ani osób. Nie opisuj
ludzi (twarzy, wyglądu) - tylko rzeczy, urządzenia i pomieszczenia.

Odpowiedz WYŁĄCZNIE w formacie:
DZIALANIE: <co zostało zrobione w ramach działań korekcyjnych, 1-3 zdania>
KORYGUJACE: <działania zapobiegające powtórzeniu, TYLKO jeśli wyraźnie je widać na zdjęciach, np. nowa osłona, oznakowanie; w przeciwnym razie "brak">
Bez dodatkowych komentarzy, nagłówków ani markdown."""


def _image_to_b64(fileobj, max_side=1280):
    """Zmniejsza zdjęcie (mniej tokenów i szybsza odpowiedź); gdy się nie da - wysyła oryginał."""
    raw = fileobj.read()
    try:
        import io
        from PIL import Image
        img = Image.open(io.BytesIO(raw))
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, "JPEG", quality=85)
        raw = buf.getvalue()
    except Exception:  # noqa: BLE001 - np. HEIC bez obsługi: wysyłamy bajty bez zmian
        pass
    return base64.b64encode(raw).decode("utf-8")


def describe_corrective_actions(photos, description="", location=""):
    """Opis działań na podstawie zdjęć-dowodów. Zwraca dict
    {available, corrective_action, preventive_action, error}; nigdy nie podnosi wyjątku."""
    empty = {"available": True, "corrective_action": None, "preventive_action": None, "error": None}
    if not _is_configured():
        return dict(empty, available=False, error="Azure OpenAI nie jest skonfigurowane.")
    if not photos:
        return dict(empty, error="Brak zdjęć do opisania.")
    try:
        client = AzureOpenAI(
            azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
            api_key=settings.AZURE_OPENAI_KEY,
            api_version=settings.AZURE_OPENAI_API_VERSION,
            timeout=REQUEST_TIMEOUT_SECONDS,
            max_retries=1,
        )
        prompt = ACTIONS_PROMPT_TEMPLATE.format(
            description=description or "(brak opisu)", location=location or "(brak)",
        )
        content = [{"type": "text", "text": prompt}]
        for photo in photos[:4]:
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{_image_to_b64(photo)}"},
            })
        response = client.chat.completions.create(
            model=settings.AZURE_OPENAI_DEPLOYMENT,
            messages=[{"role": "user", "content": content}],
            max_tokens=300,
            temperature=0.3,
        )
        text = response.choices[0].message.content.strip()
        corrective, preventive = None, None
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if line.upper().startswith("DZIALANIE:") or line.upper().startswith("DZIAŁANIE:"):
                corrective = line.split(":", 1)[1].strip() or None
            elif line.upper().startswith("KORYGUJACE:") or line.upper().startswith("KORYGUJĄCE:"):
                value = line.split(":", 1)[1].strip()
                if value and value.lower().strip(". ") not in ("brak", "-"):
                    preventive = value
        if corrective is None and preventive is None:
            corrective = text  # model nie trzymał się formatu - całość jako opis działań
        return dict(empty, corrective_action=corrective, preventive_action=preventive)
    except Exception as exc:  # noqa: BLE001 - AI nie może wywalić formularza
        return dict(empty, error=str(exc))
