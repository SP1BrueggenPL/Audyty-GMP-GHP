import re

from accounts.models import eligible_area_users
from django import forms
from django.contrib.auth import get_user_model

from .models import AreaCode, Department, Inspection, NonConformity

User = get_user_model()

AREA_DETAIL_CHOICES = {
    AreaCode.WCE_WPP: [
        ("WCE - PRODUKCJA", "Produkcja"),
        ("WPP - PAKOWNIA", "Pakownia"),
    ],
    AreaCode.MIX: [("MIKSOWANIE", "MIX - Miksowanie")],
    AreaCode.WLS: [("WLS", "WLS - Magazyn")],
    AreaCode.WED: [("DZIAŁ TECHNICZNY", "Dział techniczny (WED)")],
}

# Lokalizacje/miejsca do wyboru dla niezgodności w inspekcjach Działu Technicznego (WED) -
# zamiast dowolnego pola tekstowego, żeby ujednolicić nazewnictwo w rejestrze i raportach.
WED_LOCATION_CHOICES = [
    "Warsztat elektryków (przy śluzie)",
    "Regał DT w Magazynie (niedaleko magazynku aromatów)",
    "Warsztat",
    "Kontener - magazynek chemii",
    "Kontener - magazynek części zamiennych",
    "Magazynek elektroniki",
    "Biuro DT (sprawdzenie dokumentacji)",
    "Warsztat przy rampie 1",
]


def derive_department(area_code, area_detail):
    area_detail = (area_detail or "").upper()
    if area_code == AreaCode.WCE_WPP:
        if "KONFEKCJ" in area_detail:
            return Department.KONF
        return Department.WPP if "WPP" in area_detail else Department.WCE
    if area_code == AreaCode.MIX:
        return Department.KONF
    if area_code == AreaCode.WLS:
        return Department.WLS
    if area_code == AreaCode.WED:
        return Department.WED
    return Department.WED


class InspectionSummaryForm(forms.Form):
    summary_good = forms.CharField(
        label="Co było ok", required=False, widget=forms.Textarea(attrs={"rows": 4}),
    )
    summary_to_fix = forms.CharField(
        label="Co jest do poprawki", required=False, widget=forms.Textarea(attrs={"rows": 4}),
    )
    comment = forms.CharField(
        label="Komentarz", required=False, widget=forms.Textarea(attrs={"rows": 3}),
    )
    mail_to = forms.CharField(
        label="Do", required=False,
        widget=forms.TextInput(attrs={"placeholder": "adresy rozdzielone przecinkami"}),
    )
    mail_cc = forms.CharField(
        label="DW (kopia)", required=False,
        widget=forms.TextInput(attrs={"placeholder": "adresy rozdzielone przecinkami"}),
    )
    mail_subject = forms.CharField(label="Temat", required=False, max_length=200)
    mail_body = forms.CharField(
        label="Treść maila", required=False, widget=forms.Textarea(attrs={"rows": 18}),
    )

    @staticmethod
    def _clean_addresses(raw, field_label):
        addresses = [a.strip() for a in re.split(r"[,;\s]+", raw or "") if a.strip()]
        invalid = []
        for address in addresses:
            try:
                forms.EmailField().clean(address)
            except forms.ValidationError:
                invalid.append(address)
        if invalid:
            raise forms.ValidationError(
                f"{field_label}: nieprawidłowy adres e-mail: " + ", ".join(invalid) + "."
            )
        return ", ".join(addresses)

    def clean_mail_to(self):
        return self._clean_addresses(self.cleaned_data.get("mail_to", ""), "Do")

    def clean_mail_cc(self):
        return self._clean_addresses(self.cleaned_data.get("mail_cc", ""), "DW")


class ResponsibleActionForm(forms.ModelForm):
    """Część formularza wypełniana przez osobę odpowiedzialną za obszar."""

    class Meta:
        model = NonConformity
        fields = [
            "root_cause", "corrective_action", "corrective_action_date",
            "preventive_action", "planned_preventive_date", "actual_preventive_date",
        ]
        widgets = {
            "root_cause": forms.Textarea(attrs={"rows": 3}),
            "corrective_action": forms.Textarea(attrs={"rows": 3}),
            "preventive_action": forms.Textarea(attrs={"rows": 3}),
            "corrective_action_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "planned_preventive_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "actual_preventive_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }


class AuditorReviewForm(forms.ModelForm):
    """Część formularza wypełniana przez inspektora (status i uwagi)."""

    class Meta:
        model = NonConformity
        fields = ["status", "auditor_comment", "responsible_person"]
        widgets = {"auditor_comment": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        department = self.instance.department if self.instance else None
        shift = self.instance.shift if self.instance else None
        self.fields["responsible_person"].queryset = (
            eligible_area_users(department, shift).order_by("last_name", "first_name")
        )


class InspectionAdminEditForm(forms.ModelForm):
    """Pełna edycja inspekcji (nagłówek + ponowne wypełnienie checklisty punkt po
    punkcie) - dostępna dla Inspektora, QualityAdmin, Helpdesku i superużytkownika,
    niezależnie od statusu inspekcji. Przedstawiciele obszaru są obsługiwani poza
    tym formularzem (pole area_rep_ids w widoku, ten sam widget co przy nowej
    inspekcji) - stąd brak area_representatives w Meta.fields."""

    class Meta:
        model = Inspection
        fields = [
            "inspected_at", "area_detail", "shift", "inspector",
            "lines_working", "lines_not_working_cleaning", "lines_not_working_stopped", "rooms_checked",
            "status", "summary_good", "summary_to_fix", "comment", "report_recipients",
        ]
        widgets = {
            "inspected_at": forms.DateTimeInput(attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"),
            "lines_working": forms.Textarea(attrs={"rows": 2}),
            "lines_not_working_cleaning": forms.Textarea(attrs={"rows": 2}),
            "lines_not_working_stopped": forms.Textarea(attrs={"rows": 2}),
            "rooms_checked": forms.Textarea(attrs={"rows": 2, "class": "rooms-checked-textarea"}),
            "summary_good": forms.Textarea(attrs={"rows": 3}),
            "summary_to_fix": forms.Textarea(attrs={"rows": 3}),
            "comment": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["inspected_at"].input_formats = ["%Y-%m-%dT%H:%M"]
        self.fields["inspector"].queryset = User.objects.all().order_by("last_name", "first_name")
        self._setup_area_detail()

    def _setup_area_detail(self):
        """Obszar jako lista rozwijana zależna od typu checklisty (Produkcja/Pakownia dla WCE+WPP,
        jedna pozycja dla pozostałych). Wartość zapisana wcześniej, a spoza listy (stare inspekcje),
        zostaje dodana do wyboru, żeby edycja jej nie gubiła. Autozapis dopuszcza brak wyboru."""
        area_code = self.instance.template.area_code if self.instance and self.instance.template_id else None
        choices = list(AREA_DETAIL_CHOICES.get(area_code, []))
        current = self.instance.area_detail if self.instance else ""
        if current and current not in [value for value, _label in choices]:
            choices.append((current, current))
        autosave = self.data.get("autosave") == "1" if self.is_bound else False
        if len(choices) == 1:
            required = False
            blank = []
            if not current:
                self.initial["area_detail"] = choices[0][0]
        else:
            required = not autosave
            blank = [("", "— wybierz obszar —")]
        self.fields["area_detail"] = forms.ChoiceField(
            label=self.fields["area_detail"].label, required=required, choices=blank + choices,
        )


class StandaloneNonConformityForm(forms.ModelForm):
    """Formularz dodania niezgodności poza pełną inspekcją (np. znaleziona ad-hoc)."""

    class Meta:
        model = NonConformity
        fields = [
            "inspection_date", "department", "shift", "area_representative",
            "gmp_category", "checklist_point_label", "point_description", "location_detail",
            "description", "responsible_person",
        ]
        widgets = {
            "inspection_date": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["responsible_person"].queryset = eligible_area_users().order_by("last_name", "first_name")
