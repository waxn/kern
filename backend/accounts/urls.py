from django.urls import path

from . import views as v

urlpatterns = [
    path("site", v.site_info),
    path("setup", v.setup),
    path("setup/restore", v.setup_restore),
    path("auth/login", v.login_view),
    path("auth/logout", v.logout_view),
    path("auth/start", v.handoff_start),
    path("auth/handoff", v.handoff_view),
    path("auth/accept", v.accept_view),
    path("auth/signup", v.signup),
    path("auth/password", v.change_password),
    path("auth/profile", v.update_profile),
    path("auth/2fa", v.two_factor),
    path("auth/2fa/setup", v.two_factor_setup),
    path("auth/2fa/confirm", v.two_factor_confirm),
    path("auth/2fa/disable", v.two_factor_disable),
    path("auth/2fa/recovery", v.two_factor_recovery),
    path("admin/users", v.admin_users),
    path("admin/users/<int:user_id>", v.admin_user_detail),
    path("admin/users/<int:user_id>/sign-out", v.admin_user_sign_out),
    path("admin/site", v.admin_site),
]
