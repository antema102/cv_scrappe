"""Tests des réglages des chaînes WhatsApp (whatsapp_script/channels.json)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from wa_settings import Channel, SettingsError, load_settings

MG = {"name": "WipWork Madagascar", "link": "https://whatsapp.com/channel/0029VaABC"}


def write(tmp: str, data: object) -> Path:
    path = Path(tmp) / "channels.json"
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


class LoadSettingsTest(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.tmp = self._dir.name

    def tearDown(self) -> None:
        self._dir.cleanup()

    def test_defaults_applied(self) -> None:
        settings, errors = load_settings(write(self.tmp, {"countries": {"madagascar": {"channels": [MG]}}}))
        s = settings[0]
        self.assertEqual((s.country.code, s.profile, s.max_posts_per_run, s.max_age_days),
                         ("madagascar", "my_custom_profile_whatsapp", 20, 2))
        self.assertEqual(s.api_name, s.country.offers_api_name)
        self.assertEqual(s.channels[0].key, "0029VaABC")
        self.assertEqual(errors, [])

    def test_country_value_overrides_defaults(self) -> None:
        settings, _ = load_settings(write(self.tmp, {
            "defaults": {"max_posts_per_run": 20},
            "countries": {"cameroun": {"channels": [MG], "max_posts_per_run": 10}},
        }))
        self.assertEqual(settings[0].max_posts_per_run, 10)

    def test_cli_overrides_file(self) -> None:
        path = write(self.tmp, {"countries": {"madagascar": {"channels": [MG], "max_posts_per_run": 10, "max_age_days": 5}}})
        settings, _ = load_settings(path, max_posts=3, max_age_days=0)
        self.assertEqual((settings[0].max_posts_per_run, settings[0].max_age_days), (3, 0))

    def test_daily_minimum_defaults_and_overrides(self) -> None:
        settings, _ = load_settings(write(self.tmp, {
            "defaults": {"passes_per_day": 2},
            "countries": {"madagascar": {"channels": [MG]}, "cameroun": {"channels": [{"name": "Wipwork Cameroun"}],
                                                                        "min_posts_per_day": 20}},
        }))
        self.assertEqual([(s.min_posts_per_day, s.passes_per_day) for s in settings], [(30, 2), (20, 2)])
        settings, _ = load_settings(write(self.tmp, {"countries": {"madagascar": {"channels": [MG]}}}),
                                    min_posts_per_day=0)
        self.assertEqual((settings[0].min_posts_per_day, settings[0].passes_per_day), (0, 3))

    def test_zero_passes_per_day_refused(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(write(self.tmp, {"countries": {"madagascar": {"channels": [MG], "passes_per_day": 0}}}))

    def test_country_alias_accepted(self) -> None:
        settings, _ = load_settings(write(self.tmp, {"countries": {"MDG": {"channels": [MG]}}}))
        self.assertEqual(settings[0].country.code, "madagascar")

    def test_unknown_country_raises(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(write(self.tmp, {"countries": {"atlantide": {"channels": [MG]}}}))

    def test_facebook_profile_refused(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(write(self.tmp, {"countries": {"madagascar": {
                "channels": [MG], "profile": "my_custom_profile_facebook_share"}}}))

    def test_channel_without_name_raises(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(write(self.tmp, {"countries": {"madagascar": {"channels": [{"link": MG["link"]}]}}}))

    def test_country_without_channels_is_inactive(self) -> None:
        settings, errors = load_settings(write(self.tmp, {"countries": {
            "cameroun": {"channels": []}, "madagascar": {"channels": [MG]}}}))
        self.assertEqual([s.country.code for s in settings], ["madagascar"])
        self.assertEqual(errors, [])

    def test_unreadable_file_raises(self) -> None:
        with self.assertRaises(SettingsError):
            load_settings(write(self.tmp, "{"))
        with self.assertRaises(SettingsError):
            load_settings(Path(self.tmp) / "absent.json")

    def test_same_channel_in_two_countries_dropped_from_both(self) -> None:
        other = {"name": "Autre", "link": "https://whatsapp.com/channel/0029VaXYZ"}
        settings, errors = load_settings(write(self.tmp, {"countries": {
            "madagascar": {"channels": [MG, other]}, "cameroun": {"channels": [MG]}}}))
        self.assertEqual([(s.country.code, [c.key for c in s.channels]) for s in settings],
                         [("madagascar", ["0029VaXYZ"])])
        self.assertEqual(len(errors), 1)
        self.assertIn("0029VaABC", errors[0])

    def test_malformed_link_key_falls_back_to_name(self) -> None:
        self.assertEqual(Channel("WipWork Madagascar", "https://example.com/x").key, "wipwork madagascar")
        self.assertEqual(Channel("WipWork Madagascar", "").key, "wipwork madagascar")


if __name__ == "__main__":
    unittest.main()
