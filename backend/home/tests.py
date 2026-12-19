"""The home page's API: search through Kern's own SearXNG, today, mail at a glance, weather."""
import datetime as dt
from unittest import mock

from django.test import TestCase

from home import views
from notes.models import Setting, Task
from notes.tests import authed


def fake(json_body, status=200):
    r = mock.Mock(status_code=status)
    r.json.return_value = json_body
    r.raise_for_status = mock.Mock() if status < 400 else mock.Mock(side_effect=views.requests.HTTPError())
    return r


class SearchTests(TestCase):
    def setUp(self):
        self.c = authed()

    def test_results_are_cleaned_and_searxng_is_asked_for_json(self):
        body = {"results": [
            {"url": "https://example.com/a", "title": "A", "content": "x" * 2000, "engine": "duckduckgo"},
            {"url": "javascript:alert(1)", "title": "evil"},
            {"url": "data:text/html,hi", "title": "evil too"},
            {"url": "https://example.com/b", "title": "B", "thumbnail": "javascript:x"},
        ], "suggestions": ["more"], "answers": ["42"], "infoboxes": []}
        with mock.patch.object(views.requests, "get", return_value=fake(body)) as get:
            j = self.c.get("/api/home/search", {"q": "kern", "category": "nonsense", "page": "99"}).json()
        url, = get.call_args.args
        params = get.call_args.kwargs["params"]
        self.assertTrue(url.endswith("/search"))
        self.assertEqual((params["format"], params["categories"], params["pageno"]), ("json", "general", 20))
        self.assertEqual([r["url"] for r in j["results"]], ["https://example.com/a", "https://example.com/b"])
        self.assertEqual(len(j["results"][0]["content"]), 600)
        self.assertIsNone(j["results"][1]["thumbnail"])
        self.assertEqual((j["answers"], j["suggestions"]), (["42"], ["more"]))

    def test_empty_query_and_searxng_down(self):
        self.assertEqual(self.c.get("/api/home/search", {"q": "  "}).json()["results"], [])
        with mock.patch.object(views.requests, "get", side_effect=views.requests.ConnectionError()):
            r = self.c.get("/api/home/search", {"q": "x"})
        self.assertEqual(r.status_code, 502)

    def test_signed_out_is_refused(self):
        from rest_framework.test import APIClient

        self.assertEqual(APIClient(HTTP_X_KERN="1").get("/api/home/search", {"q": "x"}).status_code, 401)


class TodayTests(TestCase):
    def setUp(self):
        self.c = authed()

    def test_open_tasks_due_today_or_earlier_and_ticking_one_off(self):
        today = dt.date.today()
        Task.objects.create(title="Pay rent", due=today - dt.timedelta(days=1))
        Task.objects.create(title="Later", due=today + dt.timedelta(days=3))
        Task.objects.create(title="Done", due=today, done=True)
        j = self.c.get("/api/home/today").json()
        self.assertEqual([t["title"] for t in j["tasks"]], ["Pay rent"])
        self.assertEqual(j["events"], [])  # no two-factor session: the calendar (mail) stays out
        tid = j["tasks"][0]["id"]
        self.assertTrue(self.c.post(f"/api/home/tasks/{tid}/done", {"done": True}, format="json").json()["done"])
        self.assertEqual(self.c.get("/api/home/today").json()["tasks"], [])
        self.assertEqual(self.c.post("/api/home/tasks/nope/done", {}, format="json").status_code, 404)

    def test_mail_needs_two_factor_like_mail_itself(self):
        self.assertEqual(self.c.get("/api/home/mail").json(), {"connected": False, "needs": "2fa"})


class WeatherTests(TestCase):
    def setUp(self):
        self.c = authed()
        views._weather.clear()

    def test_place_is_looked_up_once_then_forecast_is_cached(self):
        geo = {"results": [{"name": "Oslo", "admin1": "Oslo", "country_code": "NO", "latitude": 59.91273,
                            "longitude": 10.74609, "timezone": "Europe/Oslo"}]}
        forecast = {"current": {"temperature_2m": -3.2, "apparent_temperature": -7, "weather_code": 71,
                                "wind_speed_10m": 9, "is_day": 0},
                    "current_units": {"temperature_2m": "°C", "wind_speed_10m": "km/h"},
                    "daily": {"time": ["2026-12-19"], "weather_code": [71], "temperature_2m_max": [-1],
                              "temperature_2m_min": [-6], "precipitation_probability_max": [80]}}
        with mock.patch.object(views.requests, "get", side_effect=[fake(geo), fake(forecast)]) as get:
            j = self.c.put("/api/home/weather", {"place": "oslo"}, format="json").json()
        self.assertEqual(get.call_count, 2)
        self.assertEqual(j["place"]["name"], "Oslo, Oslo, NO")
        self.assertEqual((j["current"]["temp"], j["days"][0]["rain"]), (-3.2, 80))
        self.assertEqual(Setting.objects.get(key=views.WEATHER_KEY).value["lat"], 59.913)
        with mock.patch.object(views.requests, "get") as get:
            self.assertEqual(self.c.get("/api/home/weather").json()["current"]["code"], 71)
        get.assert_not_called()

    def test_unknown_place_and_no_place(self):
        self.assertEqual(self.c.get("/api/home/weather").json(), {"place": None})
        with mock.patch.object(views.requests, "get", return_value=fake({"results": []})):
            self.assertEqual(self.c.put("/api/home/weather", {"place": "Nowhere"}, format="json").status_code, 400)
        self.assertEqual(self.c.put("/api/home/weather", {"place": ""}, format="json").json(), {"place": None})
