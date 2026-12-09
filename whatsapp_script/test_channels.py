"""Tests de l'orchestration (whatsapp_script/channels.py) avec un faux WhatsApp : ni Chrome, ni réseau."""

from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _paths
import channels
import scraper as fb
import share
import visuals
import wa_select
import wa_state
from channels import block_file, lock_file, main, parse_args, run
from countries import find_country
from wa_errors import AccountRestricted, ChannelUnavailable, PostFailed, ProfileStop
from wa_settings import Channel, CountryChannels

NOW = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
SITE = share.DEFAULT_SITE_URL


def offer(i: int, country: str = "Madagascar", **kw: object) -> dict:
    base = {
        "id": f"o{i}", "name": f"Poste {i}", "slug": f"poste-{i}", "status": "active", "isPublic": True,
        "moderationStatus": "approve", "proprietaire": {"name": f"Société {i}"}, "lieu": "Antananarivo",
        "contrat": "CDD", "createdAt": f"2026-12-08T0{i % 10}:00:00.000Z", "expiresAt": "2027-01-08T00:00:00.000Z",
        "targetCountries": [country],
    }
    base.update(kw)
    return base


def chan(name: str) -> Channel:
    return Channel(name, f"https://whatsapp.com/channel/{name}")


def settings(code: str, profile: str, *names: str, max_posts: int = 20, min_per_day: int = 0,
             passes: int = 3) -> CountryChannels:
    country = find_country(code)
    return CountryChannels(country, tuple(chan(n) for n in names), profile, country.offers_api_name, max_posts, 2,
                           min_per_day, passes)


class Before:
    """Exception levée par le faux publish AVANT le marqueur « publishing » (rien n'a pu partir)."""

    def __init__(self, exc: Exception) -> None:
        self.exc = exc


class FakeWorld:
    """Faux WhatsApp : sessions par profil, chaînes, effets de chaque publish (statut, exception, fonction)."""

    def __init__(self) -> None:
        self.log: list[tuple] = []
        self.open_errors: dict[str, Exception] = {}
        self.effects: dict[str, list] = {}  # profil -> effets successifs ; vide = "posted"
        self.offers: dict[str, object] = {}  # api_name -> liste d'offres ou exception
        self.render_errors: set[str] = set()
        self.images: list = []  # image passée à chaque publish (None = texte seul)

    def open_session(self, profile: str, args: object):
        world = self

        class Publisher:
            channel = ""

            def open_channel(self, channel: Channel) -> None:
                world.log.append(("open", profile, channel.name))
                if channel.name in world.open_errors:
                    raise world.open_errors[channel.name]
                self.channel = channel.name

            def publish(self, image: Path | None, caption: str, on_publishing):
                world.images.append(image)
                effects = world.effects.get(profile) or []
                effect = effects.pop(0) if effects else "posted"
                if isinstance(effect, Before):
                    world.log.append(("publish", profile, self.channel, caption.split("\n")[0]))
                    raise effect.exc
                on_publishing()
                world.log.append(("publish", profile, self.channel, caption.split("\n")[0]))
                if isinstance(effect, Exception):
                    raise effect
                return effect() if callable(effect) else effect

        @contextmanager
        def session():
            self.log.append(("session", profile))
            yield Publisher()

        return session()

    def fetch(self, api_url: str, api_name: str):
        value = self.offers.get(api_name, [])
        if isinstance(value, Exception):
            raise value
        return value, len(value)

    def render(self, offer: dict, channel_key: str, lang: str, site_url: str, today) -> Path:
        if offer["id"] in self.render_errors:
            raise visuals.VisualError("rendu impossible")
        path = _paths.OUTPUT_DIR / f"{channel_key}_{offer['id']}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"\x89PNG")
        return path

    def published(self, channel: str | None = None) -> list[str]:
        return [item[3] for item in self.log if item[0] == "publish" and (channel is None or item[2] == channel)]

    def sessions(self) -> list[str]:
        return [item[1] for item in self.log if item[0] == "session"]


class ChannelsRunTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(_paths, "OUTPUT_DIR", Path(self._dir.name))
        self.patch.start()
        self.world = FakeWorld()
        self.sleep = mock.Mock()

    def tearDown(self) -> None:
        self.patch.stop()
        self._dir.cleanup()

    def run_pass(self, selected: list[CountryChannels], *argv: str, now: datetime = NOW) -> tuple[int, list]:
        with redirect_stdout(io.StringIO()):
            return run(selected, parse_args(list(argv)), self.world.open_session, fetch=self.world.fetch,
                       render=self.world.render, sleep=self.sleep, now=lambda: now)

    def state(self, code: str = "madagascar") -> dict:
        return wa_state.load_state(wa_state.state_path(code))

    def test_publishes_in_order_and_marks_state(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        code, _ = self.run_pass([settings("madagascar", "p1", "A")])
        country = find_country("madagascar")
        self.assertEqual(self.world.published(), [wa_select.caption(offer(o), country, SITE).split("\n")[0] for o in (1, 2)])
        self.assertEqual({k: v["status"] for k, v in self.state()["A"]["posted"].items()}, {"o1": "posted", "o2": "posted"})
        self.assertEqual(code, 0)
        self.sleep.assert_called_once()
        self.assertTrue(60 <= self.sleep.call_args.args[0] <= 120)

    def test_no_poster_publishes_text_only_and_marks_state(self) -> None:
        self.world.offers["Madagascar"] = [offer(1)]
        render = mock.Mock(side_effect=self.world.render)
        with redirect_stdout(io.StringIO()):
            code, _ = run([settings("madagascar", "p1", "A")], parse_args(["--no-poster"]), self.world.open_session,
                          fetch=self.world.fetch, render=render, sleep=self.sleep, now=lambda: NOW)
        render.assert_not_called()
        self.assertEqual((code, self.world.images), (0, [None]))
        self.assertEqual(self.state()["A"]["posted"]["o1"]["status"], "posted")

    def test_daily_minimum_completes_with_older_offers(self) -> None:
        new = [offer(1)]
        old = [offer(i, createdAt=f"2026-11-{i:02d}T10:00:00.000Z") for i in range(2, 30)]
        self.world.offers["Madagascar"] = new + old
        item = settings("madagascar", "p1", "A", min_per_day=30, passes=3)
        code, _ = self.run_pass([item])
        country = find_country("madagascar")
        expected = [offer(i, createdAt=f"2026-11-{i:02d}T10:00:00.000Z") for i in range(21, 30)] + new
        self.assertEqual(self.world.published(), [wa_select.caption(o, country, SITE).split("\n")[0] for o in expected])
        self.assertEqual(code, 0)
        # 2e passage du même jour : 10 de plus ; 3e passage avec 28 déjà publiées aujourd'hui : 2 seulement
        self.run_pass([item], now=NOW + timedelta(hours=8))
        self.assertEqual(len(self.world.published()), 20)
        state = self.state()
        for offer_id in list(state["A"]["posted"])[:8]:
            state["A"]["posted"][offer_id + "x"] = dict(state["A"]["posted"][offer_id])
        wa_state.save_state(wa_state.state_path("madagascar"), state)
        self.run_pass([item], now=NOW + timedelta(hours=9))
        self.assertEqual(len(self.world.published()), 22)

    def test_daily_minimum_reached_publishes_only_new_offers(self) -> None:
        self.world.offers["Madagascar"] = [offer(1, createdAt="2026-11-01T10:00:00.000Z")]
        today = {f"x{i}": {"key": f"k{i}", "status": "posted", "at": NOW.isoformat()} for i in range(30)}
        wa_state.save_state(wa_state.state_path("madagascar"), {"A": {"name": "A", "posted": today, "history": []}})
        self.run_pass([settings("madagascar", "p1", "A", min_per_day=30)])
        self.assertEqual(self.world.published(), [])
        self.assertEqual(self.world.sessions(), [])

    def test_posters_deleted_after_each_publication_even_on_failure(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2), offer(3)]
        self.world.effects["p1"] = ["posted", PostFailed("send_failed", "rien envoyé"), RuntimeError("Chrome")]
        self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(len(self.world.images), 3)
        self.assertEqual([image.exists() for image in self.world.images], [False, False, False])

    def test_preview_keeps_posters_to_look_at(self) -> None:
        self.world.offers["Madagascar"] = [offer(1)]
        self.run_pass([settings("madagascar", "p1", "A")], "--preview")
        self.assertTrue((_paths.OUTPUT_DIR / "A_o1.png").exists())

    def test_publishing_marker_written_before_publish(self) -> None:
        seen = []

        def read_marker() -> str:
            seen.append(self.state()["A"]["posted"]["o1"]["status"])
            return "posted"

        self.world.offers["Madagascar"] = [offer(1)]
        self.world.effects["p1"] = [read_marker]
        self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(seen, ["publishing"])

    def test_offer_failure_continues(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        self.world.effects["p1"] = [PostFailed("send_failed")]
        code, _ = self.run_pass([settings("madagascar", "p1", "A")])
        entry = self.state()["A"]
        self.assertNotIn("o1", entry["posted"])
        self.assertEqual(entry["posted"]["o2"]["status"], "posted")
        self.assertIn({"offer_id": "o1", "status": "send_failed"},
                      [{k: h[k] for k in ("offer_id", "status")} for h in entry["history"]])
        self.assertEqual(code, 1)

    def test_unexpected_error_after_marker_counts_as_unknown(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        self.world.effects["p1"] = [RuntimeError("bug")]
        code, _ = self.run_pass([settings("madagascar", "p1", "A")])
        posted = self.state()["A"]["posted"]
        self.assertEqual((posted["o1"]["status"], posted["o2"]["status"]), ("unknown", "posted"))
        self.assertEqual(code, 1)

    def test_three_failures_stop_channel_next_channel_runs(self) -> None:
        self.world.offers["Madagascar"] = [offer(i) for i in range(1, 6)]
        self.world.effects["p1"] = [PostFailed("send_failed")] * 5
        self.world.effects["p1"] += ["posted"] * 5
        self.run_pass([settings("madagascar", "p1", "A", "B")])
        self.assertEqual(len(self.world.published("A")), 3)
        self.assertEqual(len(self.world.published("B")), 5)

    def test_channel_unavailable_skips_to_next(self) -> None:
        self.world.offers["Madagascar"] = [offer(1)]
        self.world.open_errors["A"] = ChannelUnavailable("not_admin")
        code, reports = self.run_pass([settings("madagascar", "p1", "A", "B")])
        self.assertEqual(self.world.published("B"), ["📢 Poste 1"])
        self.assertEqual([r.error for r in reports if r.channel == "A"], ["not_admin"])
        self.assertEqual(code, 1)

    def test_session_lost_skips_profile_other_profile_runs(self) -> None:
        self.world.offers.update({"Madagascar": [offer(1)], "Cameroun": [offer(2, country="Cameroun")]})
        self.world.open_errors["A"] = ProfileStop("session WhatsApp perdue")
        code, _ = self.run_pass([settings("madagascar", "p1", "A", "B"), settings("cameroun", "p2", "C")])
        self.assertNotIn(("open", "p1", "B"), self.world.log)
        self.assertEqual(self.world.published("C"), ["📢 Poste 2"])
        self.assertEqual(code, 1)

    def test_two_cdp_timeouts_stop_profile(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2), offer(3)]
        self.world.effects["p1"] = [Before(fb.CdpTimeout("figé")), Before(fb.CdpTimeout("figé"))]
        code, _ = self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(len(self.world.published()), 2)
        self.assertEqual(self.state()["A"]["posted"], {})
        self.assertEqual(code, 1)

    def test_account_restricted_blocks_24h(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        self.world.effects["p1"] = [AccountRestricted("compte limité")]
        self.run_pass([settings("madagascar", "p1", "A")])
        blocks = json.loads(block_file().read_text(encoding="utf-8"))
        self.assertEqual(blocks["p1"]["until"], (NOW + timedelta(hours=24)).isoformat(timespec="seconds"))
        self.world.log.clear()
        code, _ = self.run_pass([settings("madagascar", "p1", "A")], now=NOW + timedelta(hours=1))
        self.assertEqual((self.world.sessions(), code), ([], 1))
        self.run_pass([settings("madagascar", "p1", "A")], "--retry-blocked", now=NOW + timedelta(hours=1))
        self.assertEqual(self.world.sessions(), ["p1"])

    def test_api_error_skips_country(self) -> None:
        self.world.offers.update({"Madagascar": share.ShareError("502"), "Cameroun": [offer(2, country="Cameroun")]})
        code, _ = self.run_pass([settings("madagascar", "p1", "A"), settings("cameroun", "p1", "C")])
        self.assertEqual(self.world.published("C"), ["📢 Poste 2"])
        self.assertEqual(code, 1)

    def test_no_offers_no_chrome(self) -> None:
        code, _ = self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual((self.world.sessions(), code), ([], 0))

    def test_foreign_country_offers_excluded(self) -> None:
        self.world.offers["Madagascar"] = [offer(1, country="Cameroun")]
        self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(self.world.published(), [])

    def test_render_failure_not_published(self) -> None:
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        self.world.render_errors.add("o1")
        self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(self.world.published(), ["📢 Poste 2"])
        self.assertIn("poster_failed", [h["status"] for h in self.state()["A"]["history"] if h["offer_id"] == "o1"])

    def test_recover_interrupted_at_start(self) -> None:
        state: dict = {}
        wa_state.mark(wa_state.channel_entry(state, chan("A")), offer(1), "publishing", NOW)
        wa_state.save_state(wa_state.state_path("madagascar"), state)
        self.world.offers["Madagascar"] = [offer(1), offer(2)]
        self.run_pass([settings("madagascar", "p1", "A")])
        self.assertEqual(self.state()["A"]["posted"]["o1"]["status"], "unknown")
        self.assertEqual(self.world.published(), ["📢 Poste 2"])

    def _debug_files(self) -> tuple[Path, Path]:
        folder = _paths.OUTPUT_DIR / "debug"
        folder.mkdir(parents=True)
        old, recent = folder / "ancienne.png", folder / "recente.json"
        for path, age_days in ((old, 3.5), (recent, 2.5)):
            path.write_bytes(b"x")
            stamp = (NOW - timedelta(days=age_days)).timestamp()
            os.utime(path, (stamp, stamp))
        return old, recent

    def test_old_diagnostics_removed_at_each_pass(self) -> None:
        old, recent = self._debug_files()
        self.run_pass([settings("madagascar", "p1", "A")])  # même sans offre à publier
        self.assertEqual((old.exists(), recent.exists()), (False, True))

    def test_preview_keeps_diagnostics(self) -> None:
        old, _ = self._debug_files()
        self.run_pass([settings("madagascar", "p1", "A")], "--preview")
        self.assertTrue(old.exists())

    def test_preview_publishes_nothing(self) -> None:
        self.world.offers["Madagascar"] = [offer(1)]
        render = mock.Mock(side_effect=self.world.render)
        with redirect_stdout(io.StringIO()):
            run([settings("madagascar", "p1", "A")], parse_args(["--preview"]), self.world.open_session,
                fetch=self.world.fetch, render=render, sleep=self.sleep, now=lambda: NOW)
        self.assertEqual(self.world.sessions(), [])
        self.assertFalse(wa_state.state_path("madagascar").exists())
        render.assert_called_once()

    def test_login_opens_each_profile_once(self) -> None:
        path = Path(self._dir.name) / "channels.json"
        path.write_text(json.dumps({"countries": {
            "madagascar": {"channels": [{"name": "A"}, {"name": "B"}]},
            "cameroun": {"channels": [{"name": "C"}], "profile": "my_custom_profile_whatsapp_cm"}}}), encoding="utf-8")
        with mock.patch("channels.wa_web.login", return_value=True) as login, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--login", "--settings-file", str(path)]), 0)
        self.assertEqual([c.args[0] for c in login.call_args_list],
                         ["my_custom_profile_whatsapp", "my_custom_profile_whatsapp_cm"])

    def test_main_publishes_through_whatsapp_web_by_default(self) -> None:
        path = Path(self._dir.name) / "channels.json"
        path.write_text(json.dumps({"countries": {"madagascar": {"channels": [{"name": "A"}]}}}), encoding="utf-8")
        with mock.patch("channels.run", return_value=(0, [])) as run_mock, redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--settings-file", str(path)]), 0)
        self.assertIs(run_mock.call_args.args[2], channels.real_session)

    def test_second_run_refused_while_lock_held(self) -> None:
        path = Path(self._dir.name) / "channels.json"
        path.write_text(json.dumps({"countries": {"madagascar": {"channels": [{"name": "A"}]}}}), encoding="utf-8")
        with fb.run_lock(lock_file()), redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--settings-file", str(path)], open_session=self.world.open_session), 1)
        self.assertEqual(self.world.sessions(), [])


if __name__ == "__main__":
    unittest.main()
