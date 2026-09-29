from django.urls import path

from .views import AIAccessViewSet

app_name = 'ai_access'

urlpatterns = [
    path('datasets/', AIAccessViewSet.as_view({'get': 'datasets'}), name='datasets'),
    # GET, not POST: this is a read, same as every other analytics endpoint --
    # and the AI catalogue's own HTTP helper reserves `post()` for confirmed
    # writes only, on purpose, so a read tool calling it would be a hole in
    # that invariant rather than a convenience.
    path('query/', AIAccessViewSet.as_view({'get': 'query'}), name='query'),
]
