from datetime import time, timedelta
from unittest import mock

from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User

from .models import MAX_SUBJECTS, AvailabilitySlot, StudyPreference, Subject, UserSubject
from .models import MatchRequest
from .services import compute_match, find_candidates, load_user, overlap_minutes, preference_similarity

PASSWORD = "StudyPass123"


def make_student(n, **extra):
    return User.objects.create_user(
        email=f"s{n}@cit.edu",
        password=PASSWORD,
        first_name=f"First{n}",
        last_name=f"Last{n}",
        student_id_no=f"21-0000-{n:03d}",
        **extra,
    )


def make_admin():
    return User.objects.create_superuser(email="admin@cit.edu", password=PASSWORD, first_name="Ada", last_name="Admin")


def make_subject(code="IT317", name="Project Management"):
    return Subject.objects.create(subject_code=code, subject_name=name)


def add_slot(user, day=1, start="09:00", end="11:00"):
    return AvailabilitySlot.objects.create(
        user=user, day_of_week=day, start_time=time.fromisoformat(start), end_time=time.fromisoformat(end)
    )


def choose(user, subject):
    return UserSubject.objects.create(user=user, subject=subject)


class SubjectCatalogTests(TestCase):
    def setUp(self):
        self.admin = make_admin()
        self.student = make_student(1)

    def test_student_cannot_open_catalog(self):
        self.client.force_login(self.student)
        self.assertEqual(self.client.get(reverse("matching:subject_list")).status_code, 403)

    def test_logged_out_user_is_sent_to_login(self):
        response = self.client.get(reverse("matching:subject_list"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("accounts:login"), response["Location"])

    def test_admin_creates_subject_with_uppercase_code(self):
        self.client.force_login(self.admin)
        response = self.client.post(
            reverse("matching:subject_create"), {"subject_code": "it317", "subject_name": "Project Management", "is_active": "on"}
        )
        self.assertRedirects(response, reverse("matching:subject_list"))
        self.assertTrue(Subject.objects.filter(subject_code="IT317").exists())

    def test_duplicate_code_is_rejected(self):
        make_subject()
        self.client.force_login(self.admin)
        response = self.client.post(reverse("matching:subject_create"), {"subject_code": "it317", "subject_name": "Other"})
        self.assertEqual(response.status_code, 200)
        self.assertIn("subject_code", response.context["form"].errors)

    def test_admin_edits_and_deletes_subject(self):
        subject = make_subject()
        self.client.force_login(self.admin)
        self.client.post(reverse("matching:subject_edit", args=[subject.pk]), {"subject_code": "IT317", "subject_name": "Renamed"})
        subject.refresh_from_db()
        self.assertEqual(subject.subject_name, "Renamed")
        self.assertFalse(subject.is_active)  # checkbox left unticked
        self.client.post(reverse("matching:subject_delete", args=[subject.pk]))
        self.assertFalse(Subject.objects.filter(pk=subject.pk).exists())


class MySubjectTests(TestCase):
    def setUp(self):
        self.student = make_student(1)
        self.other = make_student(2)
        self.subject = make_subject()
        self.client.force_login(self.student)

    def test_add_subject(self):
        response = self.client.post(reverse("matching:my_subjects"), {"subject": self.subject.pk})
        self.assertRedirects(response, reverse("matching:my_subjects"))
        self.assertTrue(UserSubject.objects.filter(user=self.student, subject=self.subject).exists())

    def test_same_subject_cannot_be_added_twice(self):
        choose(self.student, self.subject)
        response = self.client.post(reverse("matching:my_subjects"), {"subject": self.subject.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(UserSubject.objects.filter(user=self.student).count(), 1)

    def test_inactive_subject_cannot_be_added(self):
        self.subject.is_active = False
        self.subject.save()
        response = self.client.post(reverse("matching:my_subjects"), {"subject": self.subject.pk})
        self.assertEqual(UserSubject.objects.count(), 0)
        self.assertIn("subject", response.context["form"].errors)

    def test_maximum_subjects(self):
        for i in range(MAX_SUBJECTS):
            choose(self.student, make_subject(code=f"SUB{i}", name=f"Subject {i}"))
        extra = make_subject(code="EXTRA", name="One too many")
        response = self.client.post(reverse("matching:my_subjects"), {"subject": extra.pk})
        self.assertEqual(UserSubject.objects.filter(user=self.student).count(), MAX_SUBJECTS)
        self.assertEqual(response.status_code, 200)

    def test_remove_own_subject(self):
        link = choose(self.student, self.subject)
        self.client.post(reverse("matching:my_subject_remove", args=[link.pk]))
        self.assertFalse(UserSubject.objects.filter(pk=link.pk).exists())

    def test_cannot_remove_another_students_subject(self):
        link = choose(self.other, self.subject)
        response = self.client.post(reverse("matching:my_subject_remove", args=[link.pk]))
        self.assertEqual(response.status_code, 404)
        self.assertTrue(UserSubject.objects.filter(pk=link.pk).exists())

    def test_admin_cannot_open_student_pages(self):
        self.client.force_login(make_admin())
        self.assertEqual(self.client.get(reverse("matching:my_subjects")).status_code, 403)


class AvailabilityTests(TestCase):
    def setUp(self):
        self.student = make_student(1)
        self.other = make_student(2)
        self.client.force_login(self.student)
        self.url = reverse("matching:availability_list")

    def post_slot(self, day=1, start="09:00", end="11:00"):
        return self.client.post(self.url, {"day_of_week": day, "start_time": start, "end_time": end})

    def test_add_slot(self):
        self.assertRedirects(self.post_slot(), self.url)
        self.assertEqual(AvailabilitySlot.objects.filter(user=self.student).count(), 1)

    def test_end_must_be_after_start(self):
        response = self.post_slot(start="11:00", end="09:00")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AvailabilitySlot.objects.count(), 0)

    def test_overlapping_slots_are_rejected(self):
        add_slot(self.student, 1, "09:00", "11:00")
        response = self.post_slot(start="10:00", end="12:00")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(AvailabilitySlot.objects.filter(user=self.student).count(), 1)

    def test_back_to_back_slots_are_allowed(self):
        add_slot(self.student, 1, "09:00", "11:00")
        self.post_slot(start="11:00", end="12:00")
        self.assertEqual(AvailabilitySlot.objects.filter(user=self.student).count(), 2)

    def test_same_time_on_another_day_is_allowed(self):
        add_slot(self.student, 1, "09:00", "11:00")
        self.post_slot(day=2)
        self.assertEqual(AvailabilitySlot.objects.filter(user=self.student).count(), 2)

    def test_edit_own_slot(self):
        slot = add_slot(self.student)
        self.client.post(reverse("matching:availability_edit", args=[slot.pk]), {"day_of_week": 3, "start_time": "13:00", "end_time": "15:00"})
        slot.refresh_from_db()
        self.assertEqual(slot.day_of_week, 3)
        self.assertEqual(slot.start_time, time(13, 0))

    def test_edit_keeps_own_time_without_overlap_error(self):
        slot = add_slot(self.student, 1, "09:00", "11:00")
        self.client.post(reverse("matching:availability_edit", args=[slot.pk]), {"day_of_week": 1, "start_time": "09:00", "end_time": "12:00"})
        slot.refresh_from_db()
        self.assertEqual(slot.end_time, time(12, 0))

    def test_cannot_edit_or_delete_another_students_slot(self):
        slot = add_slot(self.other)
        self.assertEqual(self.client.get(reverse("matching:availability_edit", args=[slot.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("matching:availability_delete", args=[slot.pk])).status_code, 404)
        self.assertTrue(AvailabilitySlot.objects.filter(pk=slot.pk).exists())

    def test_delete_own_slot_needs_confirmation_then_post(self):
        slot = add_slot(self.student)
        confirm = self.client.get(reverse("matching:availability_delete", args=[slot.pk]))
        self.assertContains(confirm, "Are you sure")
        self.assertTrue(AvailabilitySlot.objects.filter(pk=slot.pk).exists())  # GET never deletes
        self.client.post(reverse("matching:availability_delete", args=[slot.pk]))
        self.assertFalse(AvailabilitySlot.objects.filter(pk=slot.pk).exists())

    def test_database_rejects_end_before_start(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AvailabilitySlot.objects.create(user=self.student, day_of_week=1, start_time=time(11), end_time=time(9))


class PreferenceTests(TestCase):
    def setUp(self):
        self.student = make_student(1)
        self.client.force_login(self.student)
        self.url = reverse("matching:preferences")

    def data(self, **overrides):
        data = {"study_style": "DISCUSSION", "preferred_group_size": 3, "preferred_venue": "LIBRARY"}
        data.update(overrides)
        return data

    def test_create_then_update_keeps_one_record(self):
        self.assertRedirects(self.client.post(self.url, self.data()), self.url)
        self.client.post(self.url, self.data(study_style="MIXED", preferred_group_size=5))
        self.assertEqual(StudyPreference.objects.filter(user=self.student).count(), 1)
        self.assertEqual(StudyPreference.objects.get(user=self.student).preferred_group_size, 5)

    def test_group_size_must_be_between_2_and_8(self):
        response = self.client.post(self.url, self.data(preferred_group_size=9))
        self.assertIn("preferred_group_size", response.context["form"].errors)
        self.assertEqual(StudyPreference.objects.count(), 0)


class DashboardPanelTests(TestCase):
    def test_student_dashboard_shows_matching_panel(self):
        student = make_student(1)
        self.client.force_login(student)
        response = self.client.get(reverse("accounts:student_dashboard"))
        self.assertContains(response, "Study partner matching")

    def test_admin_dashboard_shows_subject_panel(self):
        make_subject()
        self.client.force_login(make_admin())
        response = self.client.get(reverse("accounts:admin_dashboard"))
        self.assertContains(response, "Manage subjects")


class ScoringTests(SimpleTestCase):
    def test_overlap_minutes(self):
        a = [AvailabilitySlot(day_of_week=1, start_time=time(9), end_time=time(11))]
        b = [AvailabilitySlot(day_of_week=1, start_time=time(10), end_time=time(12))]
        self.assertEqual(overlap_minutes(a, b), (60, 60))

    def test_no_overlap_on_different_days(self):
        a = [AvailabilitySlot(day_of_week=1, start_time=time(9), end_time=time(11))]
        b = [AvailabilitySlot(day_of_week=2, start_time=time(9), end_time=time(11))]
        self.assertEqual(overlap_minutes(a, b), (0, 0))

    def test_preference_similarity(self):
        same = StudyPreference(study_style="MIXED", preferred_group_size=3, preferred_venue="LIBRARY")
        other = StudyPreference(study_style="MIXED", preferred_group_size=4, preferred_venue="CAFETERIA")
        self.assertEqual(preference_similarity(same, same), 1)
        self.assertAlmostEqual(preference_similarity(same, other), 1 / 3)
        self.assertEqual(preference_similarity(None, same), 0)


class MatchingRuleTests(TestCase):
    def setUp(self):
        self.subject = make_subject()
        self.alice = make_student(1)
        self.bob = make_student(2)
        for user in (self.alice, self.bob):
            choose(user, self.subject)
            add_slot(user, 1, "08:00", "18:00")

    def test_score_without_preferences(self):
        match = compute_match(load_user(self.alice.pk), load_user(self.bob.pk))
        self.assertEqual(match["score"], 80.0)  # 50% subjects + 30% availability + 0% preferences

    def test_score_with_identical_preferences(self):
        for user in (self.alice, self.bob):
            StudyPreference.objects.create(user=user, study_style="MIXED", preferred_group_size=3, preferred_venue="LIBRARY")
        match = compute_match(load_user(self.alice.pk), load_user(self.bob.pk))
        self.assertEqual(match["score"], 100.0)

    def test_candidate_needs_a_shared_subject(self):
        carol = make_student(3)
        choose(carol, make_subject("MATH101", "Math"))
        add_slot(carol, 1, "08:00", "18:00")
        self.assertEqual([m["user"] for m in find_candidates(self.alice)], [self.bob])

    def test_candidate_needs_30_minutes_of_overlap(self):
        carol = make_student(3)
        choose(carol, self.subject)
        add_slot(carol, 2, "09:00", "10:00")  # different day
        dave = make_student(4)
        choose(dave, self.subject)
        add_slot(dave, 1, "18:00", "20:00")  # touches but does not overlap
        self.assertEqual([m["user"] for m in find_candidates(self.alice)], [self.bob])

    def test_short_overlap_is_excluded(self):
        alice = make_student(5)
        eve = make_student(6)
        for user in (alice, eve):
            choose(user, self.subject)
        add_slot(alice, 3, "09:00", "11:00")
        add_slot(eve, 3, "10:45", "12:00")  # only 15 minutes shared
        self.assertEqual(find_candidates(alice), [])

    def test_suspended_admin_and_self_are_excluded(self):
        suspended = make_student(3, status=User.Status.SUSPENDED)
        choose(suspended, self.subject)
        add_slot(suspended, 1, "08:00", "18:00")
        results = find_candidates(self.alice)
        self.assertEqual([m["user"] for m in results], [self.bob])

    def test_results_are_sorted_by_score(self):
        carol = make_student(3)
        choose(carol, self.subject)
        add_slot(carol, 1, "09:00", "10:00")  # less shared time than Bob
        results = find_candidates(self.alice)
        self.assertEqual([m["user"] for m in results], [self.bob, carol])
        self.assertGreater(results[0]["score"], results[1]["score"])

    def test_no_candidates_until_student_is_ready(self):
        newcomer = make_student(9)
        self.assertEqual(find_candidates(newcomer), [])


class FindPartnersViewTests(TestCase):
    def setUp(self):
        self.subject = make_subject()
        self.alice = make_student(1)
        self.bob = make_student(2)
        self.client.force_login(self.alice)

    def test_setup_prompt_when_not_ready(self):
        response = self.client.get(reverse("matching:find_partners"))
        self.assertContains(response, "Finish your setup first")

    def test_lists_compatible_student(self):
        for user in (self.alice, self.bob):
            choose(user, self.subject)
            add_slot(user, 1, "08:00", "18:00")
        response = self.client.get(reverse("matching:find_partners"))
        self.assertContains(response, self.bob.full_name)
        self.assertContains(response, "Send request")

    def test_admin_cannot_open_search(self):
        self.client.force_login(make_admin())
        self.assertEqual(self.client.get(reverse("matching:find_partners")).status_code, 403)


class RequestFlowTests(TestCase):
    def setUp(self):
        self.subject = make_subject()
        self.alice = make_student(1)
        self.bob = make_student(2)
        for user in (self.alice, self.bob):
            choose(user, self.subject)
            add_slot(user, 1, "08:00", "18:00")
        self.client.force_login(self.alice)
        self.create_url = reverse("matching:request_create", args=[self.bob.pk])

    def send(self, **overrides):
        data = {"subject": self.subject.pk, "message": "Let's study together!"}
        data.update(overrides)
        return self.client.post(self.create_url, data)

    def make_request(self, status=MatchRequest.Status.PENDING):
        return MatchRequest.objects.create(
            requester=self.alice, receiver=self.bob, subject=self.subject, match_score=80, status=status
        )

    def test_send_request_saves_score_and_expiry(self):
        self.assertRedirects(self.send(), reverse("matching:my_requests"))
        request = MatchRequest.objects.get()
        self.assertEqual(request.requester, self.alice)
        self.assertEqual(request.receiver, self.bob)
        self.assertEqual(request.status, MatchRequest.Status.PENDING)
        self.assertEqual(request.match_score, 80)
        self.assertGreater(request.expires_at, timezone.now())

    def test_duplicate_pending_request_is_rejected(self):
        self.send()
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MatchRequest.objects.count(), 1)

    def test_cannot_request_yourself(self):
        response = self.client.get(reverse("matching:request_create", args=[self.alice.pk]))
        self.assertRedirects(response, reverse("matching:find_partners"), fetch_redirect_response=False)
        self.assertEqual(MatchRequest.objects.count(), 0)

    def test_cannot_request_an_incompatible_student(self):
        carol = make_student(3)
        add_slot(carol, 1, "08:00", "18:00")  # no shared subject
        response = self.client.post(reverse("matching:request_create", args=[carol.pk]), {"subject": self.subject.pk})
        self.assertRedirects(response, reverse("matching:find_partners"), fetch_redirect_response=False)
        self.assertEqual(MatchRequest.objects.count(), 0)

    def test_pending_request_limit(self):
        carol = make_student(3)
        choose(carol, self.subject)
        add_slot(carol, 1, "08:00", "18:00")
        self.send()
        with mock.patch("matching.forms.MAX_PENDING_REQUESTS", 1):
            response = self.client.post(reverse("matching:request_create", args=[carol.pk]), {"subject": self.subject.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(MatchRequest.objects.count(), 1)

    def test_receiver_accepts(self):
        request = self.make_request()
        self.client.force_login(self.bob)
        self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "accept"})
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.ACCEPTED)
        self.assertIsNotNone(request.responded_at)

    def test_receiver_declines(self):
        request = self.make_request()
        self.client.force_login(self.bob)
        self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "decline"})
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.DECLINED)

    def test_requester_cannot_respond_to_own_request(self):
        request = self.make_request()
        response = self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "accept"})
        self.assertEqual(response.status_code, 404)
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.PENDING)

    def test_cannot_respond_twice(self):
        request = self.make_request(MatchRequest.Status.DECLINED)
        self.client.force_login(self.bob)
        self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "accept"})
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.DECLINED)

    def test_requester_cancels_pending_request(self):
        request = self.make_request()
        self.client.post(reverse("matching:request_cancel", args=[request.pk]))
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.CANCELLED)

    def test_other_users_cannot_cancel(self):
        request = self.make_request()
        self.client.force_login(self.bob)
        self.assertEqual(self.client.post(reverse("matching:request_cancel", args=[request.pk])).status_code, 404)

    def test_delete_only_after_request_is_finished(self):
        request = self.make_request()
        self.client.post(reverse("matching:request_delete", args=[request.pk]))
        self.assertTrue(MatchRequest.objects.filter(pk=request.pk).exists())
        request.status = MatchRequest.Status.DECLINED
        request.save()
        self.client.post(reverse("matching:request_delete", args=[request.pk]))
        self.assertFalse(MatchRequest.objects.filter(pk=request.pk).exists())

    def test_pending_request_expires_after_deadline(self):
        request = self.make_request()
        MatchRequest.objects.filter(pk=request.pk).update(expires_at=timezone.now() - timedelta(days=1))
        self.client.get(reverse("matching:my_requests"))
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.EXPIRED)

    def test_email_is_shown_only_after_acceptance(self):
        request = self.make_request()
        self.assertNotContains(self.client.get(reverse("matching:my_partners")), self.bob.email)
        request.status = MatchRequest.Status.ACCEPTED
        request.responded_at = timezone.now()
        request.save()
        self.assertContains(self.client.get(reverse("matching:my_partners")), self.bob.email)

    def test_database_rejects_duplicate_pending_and_self_requests(self):
        self.make_request()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_request()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                MatchRequest.objects.create(requester=self.alice, receiver=self.alice, subject=self.subject, match_score=10)

    def test_admin_overview_is_admin_only(self):
        self.make_request()
        self.assertEqual(self.client.get(reverse("matching:admin_requests")).status_code, 403)
        self.client.force_login(make_admin())
        self.assertContains(self.client.get(reverse("matching:admin_requests")), "First1 Last1")

    def test_users_only_see_their_own_requests(self):
        self.make_request()
        carol = make_student(3)
        self.client.force_login(carol)
        self.assertNotContains(self.client.get(reverse("matching:my_requests")), "First1 Last1")


class ConfirmationAndErrorTests(TestCase):
    """Hardening: delete confirmations, POST-only actions and invalid ids."""

    def setUp(self):
        self.student = make_student(1)
        self.subject = make_subject()
        self.client.force_login(self.student)

    def test_removing_a_subject_asks_for_confirmation_first(self):
        link = choose(self.student, self.subject)
        response = self.client.get(reverse("matching:my_subject_remove", args=[link.pk]))
        self.assertContains(response, "Are you sure")
        self.assertTrue(UserSubject.objects.filter(pk=link.pk).exists())

    def test_unknown_ids_return_404_instead_of_crashing(self):
        for name in ("availability_edit", "availability_delete", "my_subject_remove", "request_delete"):
            self.assertEqual(self.client.get(reverse(f"matching:{name}", args=[99999])).status_code, 404, name)
        self.assertEqual(self.client.get(reverse("matching:request_create", args=[99999])).status_code, 404)
        self.client.force_login(make_admin())
        self.assertEqual(self.client.get(reverse("matching:subject_edit", args=[99999])).status_code, 404)
        self.assertEqual(self.client.get(reverse("matching:subject_delete", args=[99999])).status_code, 404)

    def test_unsafe_actions_reject_get_requests(self):
        for name in ("request_respond", "request_cancel"):
            self.assertEqual(self.client.get(reverse(f"matching:{name}", args=[1])).status_code, 405, name)

    def test_inactive_subject_does_not_count_for_matching(self):
        other = make_student(2)
        for user in (self.student, other):
            choose(user, self.subject)
            add_slot(user, 1, "08:00", "18:00")
        self.subject.is_active = False
        self.subject.save()
        self.assertEqual(find_candidates(self.student), [])

    def test_subject_code_is_unique_regardless_of_case_in_database(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_subject(code="it317", name="Same code, different case")
                make_subject(code="IT317", name="Duplicate")


class RequestHardeningTests(TestCase):
    def setUp(self):
        self.subject = make_subject()
        self.alice = make_student(1)
        self.bob = make_student(2)
        for user in (self.alice, self.bob):
            choose(user, self.subject)
            add_slot(user, 1, "08:00", "18:00")

    def test_cannot_accept_request_from_a_suspended_student(self):
        request = MatchRequest.objects.create(requester=self.alice, receiver=self.bob, subject=self.subject, match_score=80)
        self.alice.status = User.Status.SUSPENDED
        self.alice.save()
        self.client.force_login(self.bob)
        self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "accept"})
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.PENDING)

    def test_invalid_action_is_rejected(self):
        request = MatchRequest.objects.create(requester=self.alice, receiver=self.bob, subject=self.subject, match_score=80)
        self.client.force_login(self.bob)
        self.client.post(reverse("matching:request_respond", args=[request.pk]), {"action": "explode"})
        request.refresh_from_db()
        self.assertEqual(request.status, MatchRequest.Status.PENDING)

    def test_removing_a_finished_request_asks_for_confirmation(self):
        request = MatchRequest.objects.create(
            requester=self.alice, receiver=self.bob, subject=self.subject, match_score=80, status=MatchRequest.Status.DECLINED
        )
        self.client.force_login(self.alice)
        response = self.client.get(reverse("matching:request_delete", args=[request.pk]))
        self.assertContains(response, "Are you sure")
        self.assertTrue(MatchRequest.objects.filter(pk=request.pk).exists())

    def test_a_double_submit_race_shows_an_error_instead_of_crashing(self):
        self.client.force_login(self.alice)
        url = reverse("matching:request_create", args=[self.bob.pk])
        with mock.patch("matching.forms.MatchRequest.objects.create", side_effect=IntegrityError):
            response = self.client.post(url, {"subject": self.subject.pk, "message": "Hi"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already have a pending request")
        self.assertEqual(MatchRequest.objects.count(), 0)

    def test_suspended_partner_is_hidden_from_partner_list(self):
        MatchRequest.objects.create(
            requester=self.alice, receiver=self.bob, subject=self.subject, match_score=80, status=MatchRequest.Status.ACCEPTED,
            responded_at=timezone.now(),
        )
        self.bob.status = User.Status.SUSPENDED
        self.bob.save()
        self.client.force_login(self.alice)
        self.assertNotContains(self.client.get(reverse("matching:my_partners")), self.bob.email)
