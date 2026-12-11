from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import path

from artapp.views_panel import panel_urlpatterns
from artapp.views_public import public_urlpatterns
from artapp.views_payment import payments_urlpatterns
from artapp.views_sales import sales_urlpatterns

from . import views

urlpatterns = [
    path('admin/', admin.site.urls),

    # ---- public site
    path('', views.Index, name='index'),
    path('Aboutus', views.ABOUTUS, name='aboutus'),
    path('Contactus', views.CONTACTUS, name='contactus'),
    path('Artproductlist', views.ARTPRODUCTLIST, name='art_product_list'),
    path('ViewSingleProduct/<int:id>', views.VIEW_SINGLEPRODUCTS, name='view_singleproduct'),
    path('arttype/<int:id>/', views.arttype_detail, name='arttype_detail'),
    path('Enquiry/<int:id>', views.ENQUIRY, name='enquiry'),
    path('EnquiryDetails', views.ENQUIRY_DETAILS, name='enquiry_details'),
    path('thank_you/<int:enquirynumber>/', views.THANKYOU, name='thank_you'),

    # ---- login / account
    path('Login', views.LOGIN, name='login'),
    path('doLogin', views.doLogin, name='doLogin'),
    path('doLogout', views.doLogout, name='logout'),
    path('Dashboard', views.DASHBOARD, name='dashboard'),
    path('AdminProfile', views.ADMIN_PROFILE, name='admin_profile'),
    path('AdminProfile/update', views.ADMIN_PROFILE_UPDATE, name='admin_profile_update'),
    path('Password', views.CHANGE_PASSWORD, name='change_password'),

    # ---- artists
    path('AddArtist', views.ADD_ARTIST, name='add_artist'),
    path('ManageArtist', views.MANAGE_ARTIST, name='manage_artist'),
    path('DeleteArtist/<int:id>', views.DELETE_ARTIST, name='delete_artist'),
    path('ViewArtist/<int:id>', views.VIEW_ARTIST, name='view_artist'),
    path('EditArtist', views.EDIT_ARTIST, name='edit_artist'),

    # ---- types / mediums
    path('AddArttype', views.ADD_ARTTYPE, name='add_arttype'),
    path('AddArtmedium', views.ADD_ARTMEDIUM, name='add_artmedium'),
    path('ManageArttype', views.MANAGE_ARTTYPE, name='manage_arttype'),
    path('DeleteArttype/<int:id>', views.DELETE_ARTTYPE, name='delete_arttype'),
    path('ManageArtmedium', views.MANAGE_ARTMEDIUM, name='manage_artmedium'),
    path('DeleteArtmedium/<int:id>', views.DELETE_ARTMEDIUM, name='delete_artmedium'),

    # ---- art products
    path('AddAddartproduct', views.add_artproduct, name='add_artproduct'),
    path('ManageArtproduct', views.MANAGE_ARTPRODUCTS, name='manage_artproduct'),
    path('DeleteArtProduct/<int:id>', views.DELETE_ARTPRODUCT, name='delete_artproduct'),
    path('ViewArtProduct/<int:id>', views.VIEW_ARTPRODUCTS, name='view_artproduct'),
    path('ViewProduct/<int:prod_id>/', views.VIEW_PRODUCTS, name='view_product'),
    path('EditArtProduct', views.EDIT_ARTPRODUCTS, name='edit_artproduct'),

    # ---- enquiries
    path('EnquiryDetailsAdmin', views.TOTALENQUIRY, name='enquiry_admin_list'),
    path('TotalEnquiry', views.TOTALENQUIRY, name='totalenquiry'),
    path('AnsweredEnquiry', views.ANSWERED_ENQUIRY, name='answered_enquiry'),
    path('UnansweredEnquiry', views.UNANSWERED_ENQUIRY, name='unanswered_enquiry'),
    path('ViewEnquiry/<int:id>', views.VIEW_ENQUIRY, name='view-enquiry'),
    path('UpdateEnquiryRemark', views.UPDATE_ENQUIRY_REMARK, name='update-enquiry-remark'),
    path('SearchEnquiry', views.SEARCH_ENQUIRY, name='search_enquiry'),

    # ---- website pages
    path('Website/update', views.WEBSITE_UPDATE, name='website_update'),
] + public_urlpatterns + panel_urlpatterns + sales_urlpatterns + payments_urlpatterns + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

handler404 = 'artexhibition.views_errors.not_found'
handler403 = 'artexhibition.views_errors.forbidden'
handler500 = 'artexhibition.views_errors.server_error'
