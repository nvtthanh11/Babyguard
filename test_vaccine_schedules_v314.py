import os, sys, json, tempfile, unittest
sys.path.insert(0, "/Volumes/SSD/WORK/baby_monitor")

from vaccine_tracker import VaccineTracker
from vaccine_schedules import SCHEDULE_METADATA


class TestMultiCountryVaccinesV314(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self.tmp.close()
        os.unlink(self.tmp.name)
        self.vt = VaccineTracker(data_file=self.tmp.name)

    def tearDown(self):
        if os.path.exists(self.tmp.name):
            os.unlink(self.tmp.name)

    def test_default_country_by_language(self):
        vi = self.vt.get_schedule("2026-06-01", lang="vi")
        en = self.vt.get_schedule("2026-06-01", lang="en")
        self.assertEqual(vi["schedule_country"], "vn_moh")
        self.assertEqual(en["schedule_country"], "us_cdc")
        self.assertEqual(len(en["available_schedules"]), 5)

    def test_us_cdc_has_no_bcg_or_japanese_encephalitis(self):
        us = self.vt.get_schedule("2026-06-01", country="us_cdc", lang="en")
        all_names = " | ".join(
            v["name"].lower() for ms in us["milestones"] for v in ms["vaccines"]
        )
        self.assertIn("hepatitis b", all_names)
        self.assertIn("dtap", all_names)
        self.assertIn("mmr", all_names)
        self.assertNotIn("bcg", all_names)
        self.assertNotIn("lao", all_names)
        self.assertNotIn("japanese encephalitis", all_names)
        self.assertNotIn("viêm não nhật bản", all_names)

    def test_uk_nhs_has_menb_and_no_bcg(self):
        uk = self.vt.get_schedule("2026-06-01", country="uk_nhs", lang="en")
        all_names = " | ".join(
            v["name"].lower() for ms in uk["milestones"] for v in ms["vaccines"]
        )
        self.assertIn("menb", all_names)
        self.assertIn("6-in-1", all_names)
        self.assertNotIn("bcg", all_names)

    def test_who_global_and_custom_only(self):
        who = self.vt.get_schedule("2026-06-01", country="who_global", lang="en")
        self.assertGreater(who["total_vaccines"], 10)

        custom = self.vt.get_schedule("2026-06-01", country="custom_only", lang="en")
        self.assertEqual(custom["total_vaccines"], 0)
        added = self.vt.add_custom_vaccine("milestone_2m", "Australia Bexsero", "Meningococcal B", completed=False)
        self.assertTrue(added["id"].startswith("custom_"))
        custom2 = self.vt.get_schedule("2026-06-01", country="custom_only", lang="en")
        self.assertEqual(custom2["total_vaccines"], 1)

    def test_persist_schedule_country_choice(self):
        self.vt.set_schedule_country("uk_nhs")
        vt_reloaded = VaccineTracker(data_file=self.tmp.name)
        self.assertEqual(vt_reloaded.get_schedule_country(lang="vi"), "uk_nhs")
        with self.assertRaises(ValueError):
            vt_reloaded.set_schedule_country("invalid_country")


if __name__ == "__main__":
    unittest.main(verbosity=2)
