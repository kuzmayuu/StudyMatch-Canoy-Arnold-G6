"""Create demo accounts and sample data (safe to run many times)."""
import os
from datetime import time

from django.core.management.base import BaseCommand

from accounts.models import User
from matching.models import AvailabilitySlot, StudyPreference, Subject, UserSubject

SUBJECTS = [
    ("IT 211", "Information Management"), ("CS 221", "Data Structures and Algorithms"),
    ("MATH 101", "Discrete Mathematics"), ("IT 301", "Web Systems and Technologies"),
    ("CS 331", "Software Engineering"),
]
# email, first, last, student id, program, subject codes, (day, start, end) slots, style, group, venue
STUDENTS = [
    ("student@cit.edu", "Demo", "Student", "23-0001-001", ["IT 211", "CS 221", "IT 301"],
     [(1, 8, 12), (3, 13, 17)], "DISCUSSION", 3, "LIBRARY"),
    ("maria.santos@cit.edu", "Maria", "Santos", "23-0001-002", ["IT 211", "CS 221"],
     [(1, 9, 12), (4, 13, 16)], "DISCUSSION", 3, "LIBRARY"),
    ("juan.delacruz@cit.edu", "Juan", "Dela Cruz", "23-0001-003", ["IT 211", "IT 301", "MATH 101"],
     [(3, 14, 18), (5, 8, 11)], "PRACTICE_PROBLEMS", 4, "CLASSROOM"),
    ("ana.reyes@cit.edu", "Ana", "Reyes", "23-0001-004", ["CS 221", "CS 331"],
     [(1, 10, 14), (2, 9, 11)], "QUIET_REVIEW", 2, "LIBRARY"),
    ("carlo.lim@cit.edu", "Carlo", "Lim", "23-0001-005", ["IT 301", "CS 331"],
     [(3, 13, 16), (4, 8, 10)], "MIXED", 3, "CAFETERIA"),
]


class Command(BaseCommand):
    help = "Create demo admin/student accounts and sample matching data."

    def handle(self, *args, **options):
        password = os.environ.get("SEED_PASSWORD", "StudyMatch2026")
        subjects = {code: Subject.objects.get_or_create(subject_code=code, defaults={"subject_name": name})[0]
                    for code, name in SUBJECTS}

        if not User.objects.filter(email="admin@cit.edu").exists():
            User.objects.create_superuser("admin@cit.edu", password, first_name="Demo", last_name="Admin")

        for email, first, last, sid, codes, slots, style, size, venue in STUDENTS:
            user, created = User.objects.get_or_create(
                email=email, defaults={"first_name": first, "last_name": last, "student_id_no": sid, "role": User.Role.STUDENT})
            if not created:
                continue
            user.set_password(password)
            user.save()
            for code in codes:
                UserSubject.objects.get_or_create(user=user, subject=subjects[code])
            for day, start, end in slots:
                AvailabilitySlot.objects.create(user=user, day_of_week=day, start_time=time(start), end_time=time(end))
            StudyPreference.objects.create(user=user, study_style=style, preferred_group_size=size, preferred_venue=venue)
        self.stdout.write(self.style.SUCCESS("Demo data ready: admin@cit.edu and student@cit.edu."))
