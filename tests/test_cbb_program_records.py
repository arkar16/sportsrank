import unittest

from bs4 import BeautifulSoup

from cbb.program_records import read_program_records

from tests.archive_site import get, routes


class ProgramRecordsTest(unittest.TestCase):
    def test_private_founding_season_registry_does_not_supply_public_routes(self):
        def destinations(relative):
            doc = BeautifulSoup(get(relative), "lxml")
            return {a["href"] for a in doc.select("main a[href]")}

        seasons = read_program_records(1950)
        self.assertEqual(set(seasons), set(range(1893, 1950)))
        self.assertEqual(set(read_program_records(1894)), {1893})
        before_api = {f"/cbb/seasons/{y}" for y in range(1893, 1949)}
        for index in ("/cbb", "/cbb/seasons", "/cbb/history/champions",
                      "/cbb/history/last-place", "/cbb/history/ncaa-champions"):
            self.assertTrue(before_api.isdisjoint(destinations(index)), index)
        for path in before_api:
            get(path, expected=404)

    def test_school_totals_are_absent_from_the_public_season_archive(self):
        for path in routes(r"/cbb/seasons/\d{4}"):
            source = get(path)
            self.assertNotIn(b"school-reported", source.lower(), path)
            self.assertNotIn(b"source-notes.md", source, path)
