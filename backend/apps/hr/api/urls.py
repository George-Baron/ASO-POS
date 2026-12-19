from django.urls import path

from . import views as v

urlpatterns = [
    path("hr/directory/", v.DirectoryView.as_view()), path("hr/attendance/", v.AttendanceView.as_view()),
    path("hr/leave-types/", v.LeaveTypesView.as_view()), path("hr/leave-requests/", v.LeaveRequestsView.as_view()),
    path("hr/leave-requests/<int:pk>/cancel/", v.LeaveCancelView.as_view()), path("hr/leave-balance/", v.LeaveBalanceView.as_view()),
    path("hr/vacancies/", v.VacanciesView.as_view()), path("hr/vacancies/<int:pk>/candidates/", v.VacancyCandidatesView.as_view()),
    path("hr/vacancies/<int:pk>/close/", v.VacancyCloseView.as_view()), path("hr/candidates/<int:pk>/stage/", v.CandidateStageView.as_view()),
    path("hr/training/", v.TrainingView.as_view()), path("hr/training/records/", v.TrainingRecordView.as_view()),
    path("hr/appraisals/", v.AppraisalsView.as_view()), path("hr/appraisals/<int:pk>/write/", v.AppraisalWriteView.as_view()),
]
