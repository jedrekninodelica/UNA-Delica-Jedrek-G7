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
    # Instructor: deadlines
    path("instructor/deadlines/", views.DeadlineListView.as_view(), name="deadline_list"),
    path("instructor/deadlines/new/", views.DeadlineCreateView.as_view(), name="deadline_create"),
    path("instructor/deadlines/<int:pk>/edit/", views.DeadlineUpdateView.as_view(), name="deadline_update"),
    path("instructor/deadlines/<int:pk>/delete/", views.DeadlineDeleteView.as_view(), name="deadline_delete"),
    # Student: enrollment and deadlines
    path("student/sections/", views.StudentSectionsView.as_view(), name="student_sections"),
    path("student/deadlines/", views.StudentDeadlineListView.as_view(), name="student_deadlines"),
    path("student/deadlines/<int:pk>/add/", views.TaskFromDeadlineView.as_view(), name="task_from_deadline"),
    # Student: Focus One
    path("student/focus/", views.FocusOneView.as_view(), name="focus_one"),
    path("student/focus/<int:pk>/skip/", views.FocusSkipView.as_view(), name="focus_skip"),
    # Student: tasks
    path("student/tasks/", views.TaskListView.as_view(), name="task_list"),
    path("student/tasks/new/", views.TaskCreateView.as_view(), name="task_create"),
    path("student/tasks/<int:pk>/edit/", views.TaskUpdateView.as_view(), name="task_update"),
    path("student/tasks/<int:pk>/delete/", views.TaskDeleteView.as_view(), name="task_delete"),
    path("student/tasks/<int:pk>/<str:action>/", views.TaskStatusView.as_view(), name="task_status"),
]
