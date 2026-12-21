from django.urls import path
from django.conf.urls.static import static
from django.conf import settings

from . import views
from . import classroom_api

urlpatterns = [
    path("", views.index, name="index"),
    path("key_required/<int:uid>/", views.key_required, name="key_required"),
    path("search_users_ajax/", views.search_users_ajax, name='search_users_ajax'),
    path("classroom_workplace_login/<str:workplace_id>/", views.classroom_workplace_login, name='classroom_workplace_login'),
    path("classroom", views.classroom, name='classroom'),
    path("logged_in/", views.logged_in, name='logged_in'),
    
    # Classroom API endpoints
    path("api/classrooms/329/", classroom_api.get_classroom_329, name='api_classroom_329'),
    path("api/classrooms/329/workplaces/<str:workplace_id>/assign/", classroom_api.assign_workplace_329, name='api_assign_workplace_329'),
    path("api/classrooms/329/workplaces/<str:workplace_id>/", classroom_api.remove_workplace_329, name='api_remove_workplace_329'),
    path("api/classrooms/329/workplaces/<str:workplace_id>/screenshot/", classroom_api.upload_screenshot_329, name='api_upload_screenshot_329'),
    path("api/classrooms/329/workplaces/<str:workplace_id>/screenshots/", classroom_api.list_screenshots_329, name='api_list_screenshots_329'),
    path("api/classrooms/329/workplaces/<str:workplace_id>/screenshots/<str:filename>/", classroom_api.serve_screenshot_329, name='api_serve_screenshot_329'),
    path("api/classrooms/329/screenshots/", classroom_api.manage_screenshots_329, name='api_screenshots_329'),
    path("api/classrooms/329/screenshots/status/", classroom_api.screenshots_status_329, name='api_screenshots_status_329'),
    path("api/classrooms/329/screenshots/interval/", classroom_api.screenshots_interval_329, name='api_screenshots_interval_329'),
    path("api/classrooms/329/screenshots/dates/", classroom_api.screenshot_dates_329, name='api_screenshot_dates_329'),
    path("api/classrooms/329/screenshots/search/", classroom_api.search_screenshots_329, name='api_search_screenshots_329'),
    
    # Student Groups URLs
    path("groups/login/", views.groups_login, name='groups_login'),
    path("groups/logout/", views.groups_logout, name='groups_logout'),
    path("groups/", views.groups_list, name='groups_list'),
    path("groups/create/", views.group_create, name='group_create'),
    path("groups/<int:group_id>/", views.group_detail, name='group_detail'),
    path("groups/<int:group_id>/edit/", views.group_edit, name='group_edit'),
    path("groups/<int:group_id>/delete/", views.group_delete, name='group_delete'),
    path("groups/<int:group_id>/remove_student/<int:user_id>/", views.group_remove_student, name='group_remove_student'),
    
    # Google OAuth
    path("google_login_complete/", views.google_login_complete, name='google_login_complete'),
    path("google_link_account/", views.google_link_account, name='google_link_account'),
] + static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
