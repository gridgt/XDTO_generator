"""Тесты детерминированного генератора pairwise (L2)."""

import json
import tempfile
import unittest
from pathlib import Path

from xgen.cases import pairwise
from xgen.proof import digest


class CoveringArray(unittest.TestCase):
    def test_empty_and_single_factor(self):
        self.assertEqual(pairwise.covering_array([]), [])
        rows = pairwise.covering_array([("A", ["1", "2", "3"])])
        self.assertEqual(rows, [{"A": "1"}, {"A": "2"}, {"A": "3"}])

    def test_full_pair_coverage_heterogeneous(self):
        factors = [
            ("F1", ["a", "b", "c", "d"]),
            ("F2", ["1", "2", "3"]),
            ("F3", ["true", "false"]),
            ("F4", ["x", "y"]),
            ("F5", ["p", "q", "r"]),
        ]
        rows = pairwise.covering_array(factors, seed=0)
        cov = pairwise.pair_coverage(factors, rows)
        self.assertEqual(cov["ratio"], 1.0)
        self.assertEqual(cov["covered_pairs"], cov["total_pairs"])
        self.assertEqual(cov["uncovered"], [])
        # Строк значительно меньше полного декартова произведения (4*3*2*2*3=144).
        self.assertLess(len(rows), 30)

    def test_respects_pair_filter(self):
        factors = [
            ("Server", ["true", "false"]),
            ("ServerCall", ["true", "false"]),
            ("Global", ["true", "false"]),
        ]

        def allowed(pa, va, pb, vb):
            pair = frozenset(((pa, va), (pb, vb)))
            return pair != frozenset((("Server", "false"),
                                      ("ServerCall", "true")))

        rows = pairwise.covering_array(factors, pair_allowed=allowed, seed=0)
        for row in rows:
            self.assertTrue(
                not (row.get("Server") == "false"
                     and row.get("ServerCall") == "true"))
        cov = pairwise.pair_coverage(factors, rows, pair_allowed=allowed)
        self.assertEqual(cov["ratio"], 1.0)

    def test_deterministic_by_seed(self):
        factors = [
            ("A", ["1", "2", "3"]),
            ("B", ["x", "y"]),
            ("C", ["true", "false"]),
        ]
        r1 = pairwise.covering_array(factors, seed=42)
        r2 = pairwise.covering_array(factors, seed=42)
        self.assertEqual(r1, r2)


class BuildKind(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from xgen.model import platform, xdto

        if not platform.candidates():
            raise unittest.SkipTest("платформа 1С не установлена")
        cls.model = xdto.XDToModel.from_platform_bin(
            platform.find("8.3.27.2214"))

    def test_byte_identical_rebuild_and_full_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp) / "run1"
            d2 = Path(tmp) / "run2"
            doc1 = pairwise.build(
                self.model, "CommonModule", d1, limit=2, seed=0,
                xml_version="2.20")
            doc2 = pairwise.build(
                self.model, "CommonModule", d2, limit=2, seed=0,
                xml_version="2.20")
            self.assertEqual(doc1["coverage"]["ratio"], 1.0)
            self.assertEqual(doc1["inputs_sha256"], doc2["inputs_sha256"])
            self.assertEqual(
                (d1 / "pairwise.json").read_bytes(),
                (d2 / "pairwise.json").read_bytes())
            self.assertEqual(digest.tree_digest(d1), digest.tree_digest(d2))

    def test_excludes_dependencies_and_companions(self):
        factors, excluded = pairwise.extract_factors(
            self.model, "InformationRegister", limit=2)
        names = {item["property"] for item in factors}
        # MainFilterOnPeriod и InformationRegisterPeriodicity связаны зависимостью.
        self.assertNotIn("MainFilterOnPeriod", names)
        self.assertNotIn("InformationRegisterPeriodicity", names)
        self.assertNotIn("WriteMode", names)
        excluded_names = {item["property"] for item in excluded}
        self.assertIn("MainFilterOnPeriod", excluded_names)
        self.assertIn("InformationRegisterPeriodicity", excluded_names)
        self.assertGreater(len(names), 0)

    def test_catalog_pairwise_json_schema(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "cat"
            pairwise.build(
                self.model, "Catalog", dst, limit=2, seed=0,
                xml_version="2.20")
            stored = json.loads(
                (dst / "pairwise.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["level"], "L2")
            self.assertEqual(stored["kind"], "Catalog")
            self.assertEqual(stored["coverage"]["ratio"], 1.0)
            self.assertEqual(stored["objects"], len(stored["rows"]))

    def test_all_kinds_build_and_full_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "all"
            doc = pairwise.build_all(
                self.model, dst, limit=2, seed=0, xml_version="2.20")
            self.assertEqual(doc["level"], "L2")
            self.assertEqual(doc["kind"], "all")
            self.assertGreater(doc["helpers"], 0)
            self.assertGreater(doc["objects"], 200)
            covered = 0
            for kind, info in doc["kinds"].items():
                if info["status"] == "covered":
                    covered += 1
                    self.assertEqual(info["coverage"]["ratio"], 1.0, kind)
                    self.assertEqual(
                        info["coverage"]["covered_pairs"],
                        info["coverage"]["total_pairs"],
                        kind)
                else:
                    self.assertTrue(info.get("reason"), kind)
            self.assertGreaterEqual(covered, 30)
            ws_excl = {e["property"]: e["reason"]
                       for e in doc["kinds"]["WebService"]["excluded"]}
            hs_excl = {e["property"]: e["reason"]
                       for e in doc["kinds"]["HTTPService"]["excluded"]}
            self.assertIn("DescriptorFileName", ws_excl)
            self.assertIn("уникально", ws_excl["DescriptorFileName"])
            self.assertIn("RootURL", hs_excl)
            self.assertIn("уникален", hs_excl["RootURL"])
            stored = json.loads(
                (dst / "pairwise.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["objects"], doc["objects"])

    def test_all_kinds_deterministic_rebuild(self):
        with tempfile.TemporaryDirectory() as tmp:
            d1 = Path(tmp) / "all1"
            d2 = Path(tmp) / "all2"
            kinds = ["Catalog", "CommonModule", "HTTPService", "WebService"]
            doc1 = pairwise.build_all(
                self.model, d1, kinds=kinds, limit=2, seed=0, xml_version="2.20")
            doc2 = pairwise.build_all(
                self.model, d2, kinds=kinds, limit=2, seed=0, xml_version="2.20")
            self.assertEqual(doc1["inputs_sha256"], doc2["inputs_sha256"])
            self.assertEqual(
                (d1 / "pairwise.json").read_bytes(),
                (d2 / "pairwise.json").read_bytes())
            self.assertEqual(digest.tree_digest(d1), digest.tree_digest(d2))

    def test_pairwise_keeps_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            note = Path(tmp) / "notes.txt"
            note.write_bytes(b"mine")
            for kind in ("Catalog", "all"):
                with self.subTest(kind=kind):
                    with self.assertRaisesRegex(ValueError, "пустой каталог"):
                        pairwise.build(self.model, kind, tmp, limit=2)
                    self.assertEqual(list(Path(tmp).iterdir()), [note])
                    self.assertEqual(note.read_bytes(), b"mine")

    def test_cli_all_skipped_is_not_coverage(self):
        import contextlib
        import io

        from xgen import cli

        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "empty"
            error = io.StringIO()
            with contextlib.redirect_stderr(error):
                rc = cli.main(["gen", "pairwise", "--kind", "all", "--limit", "1",
                               "--version", "8.3.27.2214", "--dst", str(out)])
            self.assertEqual(rc, 2)
            self.assertIn("нет тестовых объектов", error.getvalue())
            self.assertFalse(out.exists())

    def test_cli_pairwise_omitted_kind(self):
        from xgen import cli

        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "cli_all"
            rc = cli.main([
                "gen", "pairwise", "--limit", "2",
                "--version", "8.3.27.2214", "--xml-version", "2.20",
                "--dst", str(dst),
            ])
            self.assertEqual(rc, 0)
            stored = json.loads(
                (dst / "pairwise.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["kind"], "all")

    def test_eds_subkinds_shared_and_only_forwarded_in_all_mode(self):
        from xgen import generate
        from xgen.commands import combine

        self.assertIs(pairwise.EDS_SUBKINDS, generate.EDS_SUBKINDS)
        self.assertIs(combine.EDS, generate.EDS_SUBKINDS)
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "only_all"
            doc = pairwise.build(
                self.model, "all", dst, limit=2, seed=0,
                xml_version="2.20", only={"Server", "Global"})
            self.assertEqual(doc["kind"], "all")
            self.assertEqual(doc["kinds"]["CommonModule"]["factors"], 2)
            self.assertEqual(doc["kinds"]["CommonModule"]["status"], "covered")
            self.assertEqual(doc["kinds"]["Catalog"]["status"], "skipped")


if __name__ == "__main__":
    unittest.main()
