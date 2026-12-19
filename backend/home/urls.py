from django.urls import path

from . import views

urlpatterns = [
    path("home/search", views.search),
    path("home/today", views.today),
    path("home/tasks/<str:pk>/done", views.task_done),
    path("home/mail", views.mail),
    path("home/weather", views.weather),
]
