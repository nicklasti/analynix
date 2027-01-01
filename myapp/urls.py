from django.urls import path

from . import views

urlpatterns = [
    path("", views.index, name="index"),
    path("overview", views.overview, name="overview"),
    path("about", views.about, name="about"),
    path("privacy", views.privacy, name="privacy"),
    path("404", views.error_404_view, name="404"),
    path("beststocks", views.beststocks, name="beststocks"),
    path("worststocks", views.worststocks, name="worststocks"),
    path("rankings", views.rankings, name="rankings"),
    path("movers", views.movers, name="movers"),
    path("spotlight", views.spotlight, name="spotlight"),
    path("leaders", views.leaders, name="leaders"),
    path("games", views.games, name="games"),
    path("word", views.word_game, name="word_game"),
    path("categories", views.connections_game, name="connections_game"),
    path("connections", views.connections_game),
    path("trivia", views.trivia_game, name="trivia_game"),
    path("fundflows", views.fund_flows, name="fund_flows"),
    path("calendar", views.calendar, name="calendar"),
    path("trackrecord", views.track_record, name="track_record"),
    path("shortsqueeze", views.shortsqueeze, name="shortsqueeze"),
    path("preview/stock/<str:ticker>.png", views.preview_stock, name="preview_stock"),
    path("preview/<slug:page>.png", views.preview_page, name="preview_page"),
    path("random", views.random_stock, name="random_stock"),
    path("api/search", views.stock_search, name="stock_search"),
    path("api/quote", views.live_quote, name="live_quote"),
    path("ads.txt", views.ads_txt, name="ads_txt"),
    path("manifest.webmanifest", views.manifest, name="manifest"),
    path("sw.js", views.service_worker, name="service_worker"),
]
