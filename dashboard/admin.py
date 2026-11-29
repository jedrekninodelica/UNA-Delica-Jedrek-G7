from django.contrib import admin

from .models import Course, Deadline, Enrollment, Section


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ["course_code", "course_title"]


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ["course", "section_name", "term", "instructor", "join_code", "is_active"]
    list_filter = ["is_active", "term"]


@admin.register(Enrollment)
class EnrollmentAdmin(admin.ModelAdmin):
    list_display = ["student", "section", "enrolled_at"]


@admin.register(Deadline)
class DeadlineAdmin(admin.ModelAdmin):
    list_display = ["title", "section", "deadline_type", "due_at"]
    list_filter = ["deadline_type"]
