"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path

from accounts.views import CitizenLoginView, CitizenLogoutView, citizen_registration
from procurement.views import (
    StaffLoginView,
    dashboard_api,
    home,
    health_check,
    public_tenders,
    staff_home,
    submit_report,
    tender_import,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('healthz/', health_check, name='health-check'),
    path('', home, name='home'),
    path('api/dashboard/', dashboard_api, name='dashboard-api'),
    path('api/tenders/', public_tenders, name='public-tenders'),
    path('api/reports/', submit_report, name='submit-report'),
    path('staff/login/', StaffLoginView.as_view(), name='staff-login'),
    path('staff/', staff_home, name='staff-home'),
    path('staff/imports/', tender_import, name='tender-import'),
    path('citizens/login/', CitizenLoginView.as_view(), name='citizen-login'),
    path('citizens/register/', citizen_registration, name='citizen-register'),
    path('citizens/logout/', CitizenLogoutView.as_view(), name='citizen-logout'),
]
