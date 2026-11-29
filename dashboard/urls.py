from django.urls import path

from . import views

urlpatterns = [
    path("", views.DashboardView.as_view(), name="dashboard"),
    path("student/", views.StudentDashboardView.as_view(), name="student_dashboard"),
    path("instructor/", views.InstructorDashboardView.as_view(), name="instructor_dashboard"),
    # Instructor: courses and sections
    path("instructor/courses/new/", views.CourseCreateView.as_view(), name="course_create"),
    path("instructor/sections/", views.SectionListView.as_view(), name="section_list"),
    path("instructor/sections/new/", views.SectionCreateView.as_view(), name="section_create"),
    path("instructor/sections/<int:pk>/", views.SectionDetailView.as_view(), name="section_detail"),
    path("instructor/sections/<int:pk>/edit/", views.SectionUpdateView.as_view(), name="section_update"),
    path("instructor/sections/<int:pk>/archive/", views.SectionArchiveView.as_view(), name="section_archive"),
    path("instructor/sections/<int:pk>/delete/", views.SectionDeleteView.as_view(), name="section_delete"),
    # Student: enrollment
    path("student/sections/", views.StudentSectionsView.as_view(), name="student_sections"),
]
