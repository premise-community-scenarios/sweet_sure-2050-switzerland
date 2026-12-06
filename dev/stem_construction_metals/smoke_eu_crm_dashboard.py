"""Verify the standalone CRM page and its navigation and CSV downloads offline."""
import argparse
import csv
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def check(path, chromium_path=None):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=chromium_path)
        context = browser.new_context(accept_downloads=True, offline=True)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(path.resolve().as_uri())
        frame = page.frame_locator("#view")
        frame.get_by_role("link", name="EU critical raw materials").click()
        expect(frame.get_by_role("heading", name="EU critical raw materials")).to_be_visible()
        expect(frame.locator("#material option")).to_have_count(51)
        expect(frame.locator("#comparison tr").filter(has_text="SPS3")).to_contain_text("885.05 kg")
        expect(frame.locator("#comparison tr").filter(has_text="SPS2")).to_contain_text("28.805 kg")
        frame.locator("#view-mode").select_option("cumulative")
        expect(frame.locator("#plot .scatterlayer .trace")).to_have_count(4)
        frame.locator("#material").select_option("Erbium")
        expect(frame.locator("#comparison tr").filter(has_text="SPS4")).to_contain_text("63.029 g")
        frame.locator("#material").select_option("Bismuth")
        expect(frame.locator("#comparison tr").filter(has_text="SPS4")).to_contain_text("unreported data")
        expect(frame.locator("#plot")).to_be_hidden()
        frame.locator("#material").select_option("Barium")
        frame.locator("#series").select_option("Baryte as barite product")
        expect(frame.locator("#note")).to_contain_text("not elemental barium")
        frame.locator("#period").select_option("later")
        expect(frame.locator("#plot .scatterlayer .trace")).to_have_count(4)
        frame.locator("#coverage").select_option("background trace")
        expect(frame.locator("#register")).to_contain_text("Lutetium")
        expect(frame.locator("#register")).not_to_contain_text("Bismuth")
        for label, expected in (
            ("Full coverage CSV", "eu_crm_coverage.csv"),
            ("Annual and phase scores CSV", "eu_crm_annual.csv"),
            ("Before and after CSV", "eu_crm_before_after.csv"),
        ):
            with page.expect_download() as item:
                frame.get_by_role("link", name=label).click()
            download = item.value
            assert download.suggested_filename == expected
            with download.path().open() as stream:
                data = list(csv.DictReader(stream))
            assert {x["scenario"] for x in data} == {"SPS1", "SPS2", "SPS3", "SPS4"}
        for label, route in (
            ("Capacity additions", "capacity"), ("Compare lifecycle scores", "comparison"),
            ("Detailed pivot", "detail-sps1"), ("Component sensitivities", "sensitivities"),
        ):
            frame.get_by_role("link", name=label, exact=True).click()
            page.wait_for_url(f"**#{route}")
            frame.get_by_role("link", name="EU critical raw materials").click()
            expect(frame.get_by_role("heading", name="EU critical raw materials")).to_be_visible()
        assert not errors, errors
        browser.close()
    print("Offline CRM chart, scenario values, coverage, downloads and original navigation passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--chromium-path", type=Path)
    args = parser.parse_args()
    check(args.file, args.chromium_path)
