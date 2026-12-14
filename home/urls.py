# home/urls.py
from django.urls import path
from . import views

app_name = "landing" 

urlpatterns = [
    path("", views.HomePageView.as_view(), name="home"),
   
]