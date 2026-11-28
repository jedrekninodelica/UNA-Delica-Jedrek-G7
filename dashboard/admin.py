from django.contrib import admin

from .models import Course, Enrollment, Section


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
