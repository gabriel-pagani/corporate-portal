from django.urls import path, re_path
from django.views.generic import RedirectView
from app.views.auth import login_view, logout_view, login_token_view, otp_setup_view
from app.views.home import home_view, tickets_view, home_layout_api
from app.views.contacts import contacts_view, contact_update_api
from app.views.dashboards import dashboards_view, dashboard_view, favorite_dashboard
from app.views.customers_vendors import (
    customers_vendors_view, customers_vendors_api, customer_vendor_forms_view, customer_vendor_add_view,
    customer_vendor_add_qive_view, customer_vendor_change_view, customer_vendor_change_qive_view,
    customer_vendor_edit_view, customer_vendor_edit_qive_view, customer_vendor_document_view,
)
from app.views.toners import toners_view, toners_api, toner_api, toner_movements_api, toner_requests_api
from app.views.notifications import notifications_view, notifications_api, notification_read_api, notifications_read_all_api
from app.views.library import (
    library_view, library_download_view, library_preview_view, library_folders_api, library_folder_api,
    library_documents_api, library_document_api,
)

app_name = 'app'

urlpatterns = [
    path('', home_view, name='home'),
    path('login/', login_view, name='login'),
    path('login/token/', login_token_view, name='login-token'),
    path('logout/', logout_view, name='logout'),
    path('two-factor/', otp_setup_view, name='otp-setup'),
    path('contacts/', contacts_view, name='contacts'),
    path('dashboards/', dashboards_view, name='dashboards'),
    path('dashboard/<int:dashboard_id>/', dashboard_view, name='dashboard'),
    path('dashboard/<int:dashboard_id>/favorite/', favorite_dashboard, name='favorite-dashboard'),
    path('toners/', toners_view, name='toners'),
    path('notifications/', notifications_view, name='notifications'),
    path('customers-vendors/', customers_vendors_view, name='customers-vendors'),
    path('customers-vendors/forms/', customer_vendor_forms_view, name='customer-vendor-forms'),
    path('customers-vendors/add/<str:token>/', customer_vendor_add_view, name='customer-vendor-add'),
    path('customers-vendors/add/<str:token>/qive/', customer_vendor_add_qive_view, name='customer-vendor-add-qive'),
    re_path(r'^customers-vendors/(?P<document>\d{11}|\d{14})/change/$', customer_vendor_edit_view, name='customer-vendor-edit'),
    re_path(r'^customers-vendors/(?P<document>\d{11}|\d{14})/change/qive/$', customer_vendor_edit_qive_view, name='customer-vendor-edit-qive'),
    re_path(r'^customers-vendors/(?P<document>\d{11}|\d{14})/change/(?P<token>[\w-]+)/$', customer_vendor_change_view, name='customer-vendor-change'),
    re_path(r'^customers-vendors/(?P<document>\d{11}|\d{14})/change/(?P<token>[\w-]+)/qive/$', customer_vendor_change_qive_view, name='customer-vendor-change-qive'),
    path('customers-vendors/documents/<int:document_id>/', customer_vendor_document_view, name='customer-vendor-document'),
    path('tickets/', tickets_view, name='tickets'),
    path('library/', library_view, name='library'),
    path('library/documents/<int:document_id>/download/', library_download_view, name='library-download'),
    path('library/documents/<int:document_id>/preview/', library_preview_view, name='library-preview'),

    # API
    path('api/home/layout/', home_layout_api, name='home-layout-api'),
    path('api/customers-vendors/', customers_vendors_api, name='customers-vendors-api'),
    path('api/contacts/<int:contact_id>/', contact_update_api, name='contact-update-api'),
    path('api/toners/', toners_api, name='toners-api'),
    path('api/toners/requests/', toner_requests_api, name='toner-requests-api'),
    path('api/toners/<int:toner_id>/', toner_api, name='toner-api'),
    path('api/toners/<int:toner_id>/movements/', toner_movements_api, name='toner-movements-api'),
    path('api/library/folders/', library_folders_api, name='library-folders-api'),
    path('api/library/folders/<int:folder_id>/', library_folder_api, name='library-folder-api'),
    path('api/library/documents/', library_documents_api, name='library-documents-api'),
    path('api/library/documents/<int:document_id>/', library_document_api, name='library-document-api'),
    path('api/notifications/', notifications_api, name='notifications-api'),
    path('api/notifications/read-all/', notifications_read_all_api, name='notifications-read-all-api'),
    path('api/notifications/<int:notification_id>/read/', notification_read_api, name='notification-read-api'),

    # Redirects
    path('ramais/', RedirectView.as_view(pattern_name='app:contacts', permanent=True)),
    path('indicadores/', RedirectView.as_view(pattern_name='app:dashboards', permanent=True)),
]
