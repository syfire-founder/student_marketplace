from django.contrib.admin.apps import AdminConfig


class BluuBaseAdminConfig(AdminConfig):
    default_site = "users.admin_site.BluuBaseAdminSite"
