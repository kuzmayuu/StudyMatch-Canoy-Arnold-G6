"""Matching logic: candidate rules (BR-11) and match score (BR-12)."""
from django.db.models import Q
from django.utils import timezone

from accounts.models import User

from .models import MIN_OVERLAP_MINUTES, MatchRequest

# BR-12: 50% shared subjects, 30% availability overlap, 20% preference similarity.
WEIGHT_SUBJECTS = 0.5
WEIGHT_AVAILABILITY = 0.3
WEIGHT_PREFERENCES = 0.2
FULL_OVERLAP_MINUTES = 600  # 10 hours of shared free time counts as a full availability score


def load_user(pk):
    """Load a user together with everything the matching rules need (few queries)."""
    return (
        User.objects.select_related("profile", "study_preference")
        .prefetch_related("user_subjects__subject", "availability_slots")
        .get(pk=pk)
    )


def _minutes(value):
    return value.hour * 60 + value.minute


def overlap_minutes(slots_a, slots_b):
    """Return (total overlap, longest single overlap) in minutes between two lists of slots."""
    total = 0
    longest = 0
    for a in slots_a:
        for b in slots_b:
            if a.day_of_week != b.day_of_week:
                continue
            start = max(_minutes(a.start_time), _minutes(b.start_time))
            end = min(_minutes(a.end_time), _minutes(b.end_time))
            if end > start:
                total += end - start
                longest = max(longest, end - start)
    return total, longest


def preference_similarity(pref_a, pref_b):
    """Share of the three preference fields that are equal (0 when either student has none)."""
    if pref_a is None or pref_b is None:
        return 0.0
    matches = [
        pref_a.study_style == pref_b.study_style,
        pref_a.preferred_group_size == pref_b.preferred_group_size,
        pref_a.preferred_venue == pref_b.preferred_venue,
    ]
    return sum(matches) / 3


def compute_match(me, other):
    """Describe the match between two loaded users, or return None if they are not candidates (BR-11)."""
    my_subjects = {us.subject_id: us.subject for us in me.user_subjects.all() if us.subject.is_active}
    their_ids = {us.subject_id for us in other.user_subjects.all() if us.subject.is_active}
    shared_ids = set(my_subjects) & their_ids
    total, longest = overlap_minutes(list(me.availability_slots.all()), list(other.availability_slots.all()))
    if not shared_ids or longest < MIN_OVERLAP_MINUTES:
        return None

    subject_part = len(shared_ids) / len(my_subjects)
    availability_part = min(total, FULL_OVERLAP_MINUTES) / FULL_OVERLAP_MINUTES
    preference_part = preference_similarity(getattr(me, "study_preference", None), getattr(other, "study_preference", None))
    score = 100 * (
        WEIGHT_SUBJECTS * subject_part + WEIGHT_AVAILABILITY * availability_part + WEIGHT_PREFERENCES * preference_part
    )
    return {
        "user": other,
        "score": round(score, 2),
        "shared_subject_ids": shared_ids,
        "shared_subjects": sorted((my_subjects[i] for i in shared_ids), key=lambda s: s.subject_code),
        "overlap_minutes": total,
        "overlap_label": f"{total // 60} h {total % 60} min",
    }


def readiness(user):
    """BR-08: a student needs at least one subject and one availability slot before matching."""
    has_subjects = user.user_subjects.filter(subject__is_active=True).exists()
    has_slots = user.availability_slots.exists()
    return {"has_subjects": has_subjects, "has_slots": has_slots, "ready": has_subjects and has_slots}


def find_candidates(user, subject_id=None):
    """Compatible students for `user`, best match first (BR-05, BR-11, BR-12)."""
    me = load_user(user.pk)
    my_ids = {us.subject_id for us in me.user_subjects.all() if us.subject.is_active}
    if not my_ids or not me.availability_slots.all():
        return []
    if subject_id is not None and subject_id not in my_ids:
        return []

    candidates = (
        User.objects.filter(role=User.Role.STUDENT, status=User.Status.ACTIVE, user_subjects__subject_id__in=my_ids)
        .exclude(pk=me.pk)
        .distinct()
        .select_related("profile", "study_preference")
        .prefetch_related("user_subjects__subject", "availability_slots")
    )
    results = []
    for other in candidates:
        match = compute_match(me, other)
        if match is None:
            continue
        if subject_id is not None and subject_id not in match["shared_subject_ids"]:
            continue
        results.append(match)
    results.sort(key=lambda m: (-m["score"], m["user"].last_name, m["user"].first_name))
    return results


def attach_connection_status(me, results):
    """Mark each result as 'partner', 'pending_sent' or 'pending_received' (or None)."""
    other_ids = [item["user"].pk for item in results]
    requests = MatchRequest.objects.filter(status__in=[MatchRequest.Status.PENDING, MatchRequest.Status.ACCEPTED]).filter(
        Q(requester=me, receiver_id__in=other_ids) | Q(receiver=me, requester_id__in=other_ids)
    )
    state = {}
    for item in requests:
        other_id = item.receiver_id if item.requester_id == me.pk else item.requester_id
        if item.status == MatchRequest.Status.ACCEPTED:
            state[other_id] = "partner"
        elif state.get(other_id) != "partner":
            state[other_id] = "pending_sent" if item.requester_id == me.pk else "pending_received"
    for item in results:
        item["connection"] = state.get(item["user"].pk)
    return results


def partners_of(user):
    """Accepted match requests involving `user`, newest first."""
    return (
        MatchRequest.objects.filter(status=MatchRequest.Status.ACCEPTED)
        .filter(Q(requester=user) | Q(receiver=user))
        .select_related("requester", "receiver", "subject", "requester__profile", "receiver__profile")
        .order_by("-responded_at")
    )


def now():
    return timezone.now()
