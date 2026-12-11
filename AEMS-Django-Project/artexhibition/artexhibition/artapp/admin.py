from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (ApplicationSample, Artist, ArtistApplication, ArtistSlot, Artmedium, Artproducts,
                     Arttype, CustomUser, Enquiry, MasterArtist, MasterArtwork, Page, Payment, SlotPlan)


@admin.register(CustomUser)
class CustomUserAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (('AEMS', {'fields': ('user_type', 'profile_pic')}),)
    add_fieldsets = UserAdmin.add_fieldsets + (('AEMS', {'fields': ('user_type', 'email')}),)
    list_display = ('username', 'email', 'user_type', 'is_active')


class SampleInline(admin.TabularInline):
    model = ApplicationSample
    extra = 0


@admin.register(ArtistApplication)
class ArtistApplicationAdmin(admin.ModelAdmin):
    list_display = ('reference', 'full_name', 'email', 'status', 'submitted_at')
    list_filter = ('status',)
    search_fields = ('reference', 'full_name', 'email')
    inlines = [SampleInline]


admin.site.register(Page)
admin.site.register(Artist)
admin.site.register(Arttype)
admin.site.register(Artmedium)
admin.site.register(Artproducts)
admin.site.register(Enquiry)
admin.site.register(SlotPlan)
admin.site.register(ArtistSlot)
admin.site.register(Payment)
admin.site.register(MasterArtist)
admin.site.register(MasterArtwork)
