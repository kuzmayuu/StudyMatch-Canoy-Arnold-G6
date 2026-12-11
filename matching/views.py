from django.contrib import messages
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_http_methods, require_POST

from accounts.decorators import role_required
from accounts.models import User

from .forms import AddSubjectForm, AvailabilitySlotForm, StudyPreferenceForm, SubjectForm
from .models import AvailabilitySlot, StudyPreference, Subject, UserSubject
from django.db.models import Q
from django.utils import timezone

from .forms import MatchRequestForm
from .models import MatchRequest
from .services import attach_connection_status, compute_match, find_candidates, load_user, partners_of, readiness

student_required = role_required(User.Role.STUDENT)
admin_required = role_required(User.Role.ADMIN)


# ---------------------------------------------------------------- Administrator: subject catalog (CRUD)
@admin_required
def subject_list(request):
    subjects = Subject.objects.annotate(student_count=Count("user_subjects")).order_by("subject_code")
    return render(request, "matching/subject_list.html", {"subjects": subjects})


@admin_required
def subject_create(request):
    if request.method == "POST":
        form = SubjectForm(request.POST)
        if form.is_valid():
            subject = form.save()
            messages.success(request, f"{subject} was added to the catalog.")
            return redirect("matching:subject_list")
        messages.error(request, "Please fix the errors below and try again.")
    else:
        form = SubjectForm()
    return render(request, "matching/subject_form.html", {"form": form, "title": "Add subject"})


@admin_required
def subject_edit(request, pk):
    subject = get_object_or_404(Subject, pk=pk)
    if request.method == "POST":
        form = SubjectForm(request.POST, instance=subject)
        if form.is_valid():
            form.save()
            messages.success(request, f"{subject} was updated.")
            return redirect("matching:subject_list")
        messages.error(request, "Please fix the errors below and try again.")
    else:
        form = SubjectForm(instance=subject)
    return render(request, "matching/subject_form.html", {"form": form, "title": f"Edit {subject.subject_code}"})


@admin_required
def subject_delete(request, pk):
    subject = get_object_or_404(Subject, pk=pk)
    if request.method == "POST":
        try:
            subject.delete()
            messages.success(request, f"{subject} was deleted.")
        except ProtectedError:
            messages.error(request, "This subject is used in match requests and cannot be deleted. Mark it inactive instead.")
        return redirect("matching:subject_list")
    return render(request, "matching/subject_confirm_delete.html", {"subject": subject})


# ---------------------------------------------------------------- Student: my subjects
@student_required
def my_subjects(request):
    if request.method == "POST":
        form = AddSubjectForm(request.POST, user=request.user)
        if form.is_valid():
            try:
                link = form.save()
            except IntegrityError:
                form.add_error(None, "This subject is already in your list.")
            else:
                messages.success(request, f"{link.subject} was added to your subjects.")
                return redirect("matching:my_subjects")
        messages.error(request, "Could not add the subject. Please check the errors below.")
    else:
        form = AddSubjectForm(user=request.user)
    mine = UserSubject.objects.filter(user=request.user).select_related("subject").order_by("subject__subject_code")
    return render(request, "matching/my_subjects.html", {"form": form, "mine": mine})


@student_required
@require_http_methods(["GET", "POST"])
def my_subject_remove(request, pk):
    link = get_object_or_404(UserSubject.objects.select_related("subject"), pk=pk, user=request.user)  # only your own records
    if request.method == "POST":
        link.delete()
        messages.success(request, f"{link.subject} was removed from your subjects.")
        return redirect("matching:my_subjects")
    context = {
        "title": "Remove subject?",
        "message": f"{link.subject} will be removed from your list. You can add it again later.",
        "confirm_label": "Yes, remove it",
        "cancel_url": "matching:my_subjects",
    }
    return render(request, "matching/confirm_action.html", context)


# ---------------------------------------------------------------- Student: availability (CRUD)
@student_required
def availability_list(request):
    if request.method == "POST":
        form = AvailabilitySlotForm(request.POST, instance=AvailabilitySlot(user=request.user))
        if form.is_valid():
            form.save()
            messages.success(request, "Availability slot added.")
            return redirect("matching:availability_list")
        messages.error(request, "Could not add the slot. Please check the errors below.")
    else:
        form = AvailabilitySlotForm()
    slots = AvailabilitySlot.objects.filter(user=request.user)
    return render(request, "matching/availability_list.html", {"form": form, "slots": slots})


@student_required
def availability_edit(request, pk):
    slot = get_object_or_404(AvailabilitySlot, pk=pk, user=request.user)
    if request.method == "POST":
        form = AvailabilitySlotForm(request.POST, instance=slot)
        if form.is_valid():
            form.save()
            messages.success(request, "Availability slot updated.")
            return redirect("matching:availability_list")
        messages.error(request, "Please fix the errors below and try again.")
    else:
        form = AvailabilitySlotForm(instance=slot)
    return render(request, "matching/availability_form.html", {"form": form})


@student_required
@require_http_methods(["GET", "POST"])
def availability_delete(request, pk):
    slot = get_object_or_404(AvailabilitySlot, pk=pk, user=request.user)
    if request.method == "POST":
        slot.delete()
        messages.success(request, "Availability slot deleted.")
        return redirect("matching:availability_list")
    context = {
        "title": "Delete time slot?",
        "message": f"The slot {slot} will be deleted. This may remove you from some match suggestions.",
        "confirm_label": "Yes, delete it",
        "cancel_url": "matching:availability_list",
    }
    return render(request, "matching/confirm_action.html", context)


# ---------------------------------------------------------------- Student: study preferences
@student_required
def preferences(request):
    instance = StudyPreference.objects.filter(user=request.user).first() or StudyPreference(user=request.user)
    if request.method == "POST":
        form = StudyPreferenceForm(request.POST, instance=instance)
        if form.is_valid():
            form.save()
            messages.success(request, "Your study preferences were saved.")
            return redirect("matching:preferences")
        messages.error(request, "Please fix the errors below and try again.")
    else:
        form = StudyPreferenceForm(instance=instance)
    return render(request, "matching/preferences.html", {"form": form})


# ---------------------------------------------------------------- Student: find partners and send requests
@student_required
def find_partners(request):
    MatchRequest.objects.expire_overdue()
    raw = request.GET.get("subject", "")
    subject_id = int(raw) if raw.isdigit() else None
    status = readiness(request.user)
    results = []
    if status["ready"]:
        results = attach_connection_status(request.user, find_candidates(request.user, subject_id))
    my_subjects_list = Subject.objects.filter(user_subjects__user=request.user).order_by("subject_code")
    context = {"results": results, "ready": status, "my_subjects": my_subjects_list, "selected_subject": subject_id}
    return render(request, "matching/find_partners.html", context)


@student_required
def request_create(request, receiver_id):
    MatchRequest.objects.expire_overdue()
    receiver = get_object_or_404(User, pk=receiver_id, role=User.Role.STUDENT, status=User.Status.ACTIVE)
    if receiver.pk == request.user.pk:
        messages.error(request, "You cannot send a request to yourself.")  # BR-13
        return redirect("matching:find_partners")
    match = compute_match(load_user(request.user.pk), load_user(receiver.pk))
    if match is None:
        messages.error(request, "This student is not a compatible partner for you.")  # BR-11
        return redirect("matching:find_partners")
    if request.method == "POST":
        form = MatchRequestForm(request.POST, requester=request.user, receiver=receiver, match=match)
        if form.is_valid():
            try:
                form.save()
            except IntegrityError:
                form.add_error(None, "You already have a pending request to this student for this subject.")
            else:
                messages.success(request, f"Your request was sent to {receiver.full_name}.")
                return redirect("matching:my_requests")
        messages.error(request, "Could not send the request. Please check the errors below.")
    else:
        form = MatchRequestForm(requester=request.user, receiver=receiver, match=match)
    return render(request, "matching/request_create.html", {"form": form, "match": match, "receiver": receiver})


@student_required
def my_requests(request):
    MatchRequest.objects.expire_overdue()
    base = MatchRequest.objects.select_related("requester", "receiver", "subject")
    context = {
        "received": base.filter(receiver=request.user),
        "sent": base.filter(requester=request.user),
    }
    return render(request, "matching/my_requests.html", context)


@student_required
@require_POST
def request_respond(request, pk):
    MatchRequest.objects.expire_overdue()
    action = request.POST.get("action")
    with transaction.atomic():
        # Lock the row so a double click cannot answer the same request twice.
        match_request = get_object_or_404(
            MatchRequest.objects.select_for_update(of=("self",)).select_related("requester"),
            pk=pk,
            receiver=request.user,  # only the receiver (BR-16)
        )
        if not match_request.is_pending:
            messages.error(request, "This request is no longer pending.")
        elif action not in ("accept", "decline"):
            messages.error(request, "Invalid action.")
        elif action == "accept" and match_request.requester.status != User.Status.ACTIVE:
            messages.error(request, "This student's account is no longer active, so the request cannot be accepted.")
        else:
            match_request.status = MatchRequest.Status.ACCEPTED if action == "accept" else MatchRequest.Status.DECLINED
            match_request.responded_at = timezone.now()
            match_request.save(update_fields=["status", "responded_at"])
            if action == "accept":
                messages.success(request, f"You are now study partners with {match_request.requester.full_name}.")
            else:
                messages.success(request, "The request was declined.")
    return redirect("matching:my_requests")


@student_required
@require_POST
def request_cancel(request, pk):
    MatchRequest.objects.expire_overdue()
    with transaction.atomic():
        match_request = get_object_or_404(MatchRequest.objects.select_for_update(), pk=pk, requester=request.user)
        if match_request.is_pending:
            match_request.status = MatchRequest.Status.CANCELLED
            match_request.save(update_fields=["status"])
            messages.success(request, "Your request was cancelled.")
        else:
            messages.error(request, "Only pending requests can be cancelled.")
    return redirect("matching:my_requests")


@student_required
@require_http_methods(["GET", "POST"])
def request_delete(request, pk):
    match_request = get_object_or_404(MatchRequest.objects.select_related("receiver", "subject"), pk=pk, requester=request.user)
    if match_request.is_pending:
        messages.error(request, "Cancel a pending request before removing it.")
        return redirect("matching:my_requests")
    if request.method == "POST":
        match_request.delete()
        messages.success(request, "The request was removed from your history.")
        return redirect("matching:my_requests")
    context = {
        "title": "Remove request?",
        "message": f"Your {match_request.get_status_display().lower()} request to {match_request.receiver.full_name} "
        f"for {match_request.subject.subject_code} will be removed from your history.",
        "confirm_label": "Yes, remove it",
        "cancel_url": "matching:my_requests",
    }
    return render(request, "matching/confirm_action.html", context)


@student_required
def my_partners(request):
    partners = []
    for item in partners_of(request.user):
        other = item.receiver if item.requester_id == request.user.pk else item.requester
        if other.status != User.Status.ACTIVE:
            continue
        partners.append({"user": other, "subject": item.subject, "since": item.responded_at})
    return render(request, "matching/my_partners.html", {"partners": partners})


# ---------------------------------------------------------------- Administrator: overview of all requests (read only)
@admin_required
def admin_requests(request):
    status = request.GET.get("status", "")
    requests_qs = MatchRequest.objects.select_related("requester", "receiver", "subject")
    if status in MatchRequest.Status.values:
        requests_qs = requests_qs.filter(status=status)
    else:
        status = ""
    context = {"requests": requests_qs[:200], "statuses": MatchRequest.Status.choices, "current": status}
    return render(request, "matching/admin_requests.html", context)
