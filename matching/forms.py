from django import forms
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from .models import (
    MAX_SUBJECTS,
    AvailabilitySlot,
    StudyPreference,
    Subject,
    UserSubject,
)
from .models import MAX_PENDING_REQUESTS, MatchRequest


class SubjectForm(forms.ModelForm):
    """Administrators manage the subject catalog."""

    class Meta:
        model = Subject
        fields = ("subject_code", "subject_name", "is_active")
        labels = {"subject_code": "Subject code", "subject_name": "Subject name", "is_active": "Active (students can select it)"}

    def clean_subject_code(self):
        code = self.cleaned_data["subject_code"].strip().upper()
        if Subject.objects.filter(subject_code__iexact=code).exclude(pk=self.instance.pk).exists():
            raise ValidationError("A subject with this code already exists.")
        return code


class AddSubjectForm(forms.Form):
    """A student adds a subject to their list (BR-07)."""

    subject = forms.ModelChoiceField(queryset=Subject.objects.none(), empty_label="Choose a subject...")

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        chosen = UserSubject.objects.filter(user=user).values_list("subject_id", flat=True)
        self.fields["subject"].queryset = Subject.objects.filter(is_active=True).exclude(pk__in=chosen)

    def clean(self):
        cleaned = super().clean()
        if UserSubject.objects.filter(user=self.user).count() >= MAX_SUBJECTS:
            raise ValidationError(f"You can select at most {MAX_SUBJECTS} subjects. Remove one first.")
        return cleaned

    def save(self):
        with transaction.atomic():
            return UserSubject.objects.create(user=self.user, subject=self.cleaned_data["subject"])


class AvailabilitySlotForm(forms.ModelForm):
    class Meta:
        model = AvailabilitySlot
        fields = ("day_of_week", "start_time", "end_time")
        widgets = {
            "start_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
            "end_time": forms.TimeInput(attrs={"type": "time"}, format="%H:%M"),
        }
        labels = {"day_of_week": "Day", "start_time": "From", "end_time": "To"}


class StudyPreferenceForm(forms.ModelForm):
    class Meta:
        model = StudyPreference
        fields = ("study_style", "preferred_group_size", "preferred_venue")
        labels = {
            "study_style": "How do you like to study?",
            "preferred_group_size": "Preferred group size",
            "preferred_venue": "Preferred place",
        }


class MatchRequestForm(forms.Form):
    """Send a partner request (BR-13 to BR-15)."""

    subject = forms.ModelChoiceField(queryset=Subject.objects.none(), empty_label=None, label="Subject to study together")
    message = forms.CharField(
        max_length=200, required=False, label="Message (optional)", widget=forms.Textarea(attrs={"rows": 3})
    )

    def __init__(self, *args, requester, receiver, match, **kwargs):
        super().__init__(*args, **kwargs)
        self.requester = requester
        self.receiver = receiver
        self.match = match
        self.fields["subject"].queryset = Subject.objects.filter(pk__in=match["shared_subject_ids"])

    def clean(self):
        cleaned = super().clean()
        subject = cleaned.get("subject")
        if subject is None:
            return cleaned
        pair = MatchRequest.objects.filter(subject=subject)
        if pair.filter(requester=self.requester, receiver=self.receiver, status=MatchRequest.Status.PENDING).exists():
            raise ValidationError("You already have a pending request to this student for this subject.")  # BR-14
        if pair.filter(requester=self.receiver, receiver=self.requester, status=MatchRequest.Status.PENDING).exists():
            raise ValidationError("This student already sent you a request for this subject. Check your received requests.")
        already = pair.filter(status=MatchRequest.Status.ACCEPTED).filter(
            Q(requester=self.requester, receiver=self.receiver) | Q(requester=self.receiver, receiver=self.requester)
        )
        if already.exists():
            raise ValidationError("You are already study partners for this subject.")
        pending = MatchRequest.objects.filter(requester=self.requester, status=MatchRequest.Status.PENDING).count()
        if pending >= MAX_PENDING_REQUESTS:
            raise ValidationError(f"You can have at most {MAX_PENDING_REQUESTS} pending requests. Cancel one first.")  # BR-15
        return cleaned

    def save(self):
        with transaction.atomic():
            return MatchRequest.objects.create(
                requester=self.requester,
                receiver=self.receiver,
                subject=self.cleaned_data["subject"],
                match_score=self.match["score"],
                message=self.cleaned_data["message"].strip(),
            )
