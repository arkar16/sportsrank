from collections import defaultdict
import unittest


from tests.archive_site import asset_url, document, get, published_routes, routes


class ConferenceArchiveTest(unittest.TestCase):
    def test_conference_membership_and_ranks_match_each_season(self):
        expected = defaultdict(list)
        for season in routes(r"/cbb/seasons/\d{4}"):
            doc = document(season)
            for row in doc.xpath("//table[@aria-labelledby='cors-ranking']/tbody/tr"):
                cells = row.xpath("./*")
                conference = cells[6].xpath("./a/@href")
                if not conference:
                    self.assertEqual(cells[6].text_content(), "—")
                    continue
                expected[conference[0]].append(tuple(cells[i].text_content() for i in (0, 1, 5, 4)))
        actual = {}
        sorter = asset_url("/cfb/assets/sort-history.js")
        pages = routes(r"/cbb/conferences/[a-z][a-z0-9-]*(?:/\d{4})?")
        for page in sorted(pages, key=lambda path: path.rsplit("/", 1)[-1]):
            doc = document(page)
            for url in doc.xpath("//main//a/@href"):
                self.assertTrue(url.startswith("/cbb/"), url)
                if url.split("#")[0] not in published_routes():
                    get(url)  # Check new interactive resources through the public entry point.
            if page.rsplit("/", 1)[-1].isdigit():
                standings = doc.xpath('//table[@aria-label="Conference standings"]')[0]
                rows = [[cell.text_content() for cell in row] for row in standings.xpath("./tbody/tr")]
                actual[page] = [
                    tuple(row[i] for i in (0, 1, 2, 4)) for row in sorted(rows, key=lambda row: int(row[0]))
                ]
                self.assertEqual(standings.xpath("./thead/tr/th[4]/text()"), ["Conf"])
                self.assertTrue(doc.xpath('//dl[contains(@class, "conference-summary")]'))
                self.assertTrue(doc.xpath('//script[@src=$url]', url=sorter))
                ooc = doc.xpath('//table[@aria-label="Out-of-conference record"]')
                if ooc:
                    self.assertEqual(ooc[0].xpath("./tfoot/tr/th/text()"), ["Total OOC"])
                def order(row):
                    if row[3] == "—":
                        return 0, 0, 0, int(row[0])
                    wins, losses = map(int, row[3].split("–"))
                    pct = wins / (wins + losses) if wins + losses else -1
                    return -pct, -wins, losses, int(row[0])
                self.assertEqual(rows, sorted(rows, key=order), page)
        self.assertTrue(expected)
        self.assertEqual(dict(expected), actual)
