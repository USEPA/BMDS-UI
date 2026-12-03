import logging
from pathlib import Path

from playwright.sync_api import Page, expect

from bmds_ui.analysis.models import Analysis

from .common import PlaywrightTestCase

# current version: {"analysis_schema_version": "1.1"}
analysis_pks = [
    ("432a6083-f9aa-4de2-a71f-a6488b4c5bf1", "dichotomous"),
    ("cfe458aa-2313-44c0-9346-f4931567bef0", "continuous summary"),
    ("09c09d22-2e1a-413c-b350-6b19969f6533", "continuous individual"),
    ("4459f728-05f7-4057-a27c-174822a0313d", "nested dichotomous"),
    ("2f86f324-911d-4194-97d1-fc7c3f5d0c72", "multitumor"),
]

logger = logging.getLogger(__name__)


def data_path():
    return Path(__file__).parents[1].absolute() / "data"


class TestContinuousIntegration(PlaywrightTestCase):
    def _wait_for_page_ready(self):
        self.page.wait_for_load_state("domcontentloaded")
        self.page.wait_for_load_state("networkidle")

    def _create_new_analysis(self) -> Page:
        self.page.goto(self.url("/"))
        self._wait_for_page_ready()
        expect(self.page.get_by_role("button", name="Create a new BMDS analysis")).to_be_visible(
            timeout=60_000
        )
        with self.page.expect_navigation():
            self.page.get_by_role("button", name="Create a new BMDS analysis").click()
        self._wait_for_page_ready()
        expect(self.page.locator("#analysis_name")).to_be_visible(timeout=30_000)
        return self.page

    def _test_continuous(self, option: str):
        page = self._create_new_analysis()

        # set main input
        page.locator("#analysis_name").fill("abc")
        page.locator("#analysis_description").fill("def")
        page.locator("#analysis_model_type").select_option("C")

        # un-select loud models
        page.locator("#select_all_loud_bayesian").click(click_count=2)

        # explicitly switch to MLE tab before interacting with frequentist controls
        page.locator("#navlink-mle").click()

        # select models
        page.locator("#select_all_frequentist_restricted").click()

        # view data tab
        page.get_by_role("link", name="Data").click()
        page.locator("#datasetType").select_option(option)
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()

        # save current settings
        page.locator('a:has-text("Settings")').click()
        page.locator("text=Save Analysis").click()

        # execute and wait until complete
        page.locator("text=Run Analysis").click()
        expect(page.locator("#controlPanel")).to_contain_text("Executing, please wait...")

        # view output summary tables
        page.locator('a:has-text("Output")').click()
        expect(page.locator("#frequentist-model-result tbody tr")).to_have_count(2)

        # display frequentist modal
        page.locator("#freq-result-0").click()
        expect(page.locator("#info-table tbody tr")).to_have_count(3)
        page.locator("#close-modal").click()

        page.locator("#selection_model").select_option("0")
        page.locator("#selection_notes").fill("selected!")
        page.locator("#selection_submit").click()
        expect(page.locator(".toast")).to_contain_text("Model selection updated.")

        page.locator('a:has-text("Logic")').click()
        expect(page.locator("#decision-logic tbody tr")).to_have_count(4)
        expect(page.locator("#rule-table tbody tr")).to_have_count(20)

        # Read-only
        page.get_by_role("button", name="Share", exact=True).click()
        with page.expect_popup() as page2_info:
            page.get_by_role("link", name="Open").first.click()
        page2 = page2_info.value

        page2.get_by_role("link", name="Settings").click()
        expect(page2.get_by_role("cell", name="abc")).to_be_visible()

        page2.get_by_role("link", name="Data").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Output").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Logic").click()
        expect(page2.get_by_role("cell", name="Decision Logic")).to_be_visible()

    def test_continuous_summary(self):
        # create new analysis and make sure we can execute, view results, and view read-only page
        self._test_continuous(option="CS")

    def test_continuous_individual(self):
        # create new analysis and make sure we can execute, view results, and view read-only page
        self._test_continuous(option="I")

    def test_degree_validation(self):
        # deleting a dose-group row keeps a still-valid user degree,
        # and lowers it (with a toast) only when it exceeds the dose groups
        page = self._create_new_analysis()
        page.locator("#analysis_model_type").select_option("C")

        page.get_by_role("link", name="Data").click()
        page.locator("#datasetType").select_option("CS")
        page.get_by_role("button", name="New").click()
        # example doses: 0, 50, 100, 200, 400 -> 5 dose groups, max degree 4
        page.get_by_role("button", name="Load an example dataset").click()

        options_table = page.locator(
            "table", has=page.locator("th", has_text="Maximum Polynomial Degree")
        )
        degree = options_table.locator("tbody tr").first.locator("td").nth(2).locator("select")

        rows = page.locator("#dataset-table tbody tr")
        toast_header = page.get_by_text("Maximum Polynomial Degree Adjusted")

        page.get_by_role("link", name="Settings").click()
        degree.select_option("3")

        # delete dose 400 -> 4 groups, max 3: user's degree kept, no toast
        page.get_by_role("link", name="Data").click()
        rows.nth(4).locator("button.btn-danger").click()
        expect(rows).to_have_count(4)
        expect(toast_header).to_have_count(0)
        page.get_by_role("link", name="Settings").click()
        expect(degree).to_have_value("3")

        # delete dose 200 -> 3 groups, max 2: degree lowered and user warned
        page.get_by_role("link", name="Data").click()
        rows.nth(3).locator("button.btn-danger").click()
        expect(rows).to_have_count(3)
        expect(toast_header).to_be_visible()
        page.get_by_role("link", name="Settings").click()
        expect(degree).to_have_value("2")

    def test_dichotomous(self):
        # create new analysis and make sure we can execute, view results, and view read-only page
        page = self._create_new_analysis()

        # set main input
        page.locator("#analysis_name").fill("abc")
        page.locator("#analysis_description").fill("def")
        page.locator("#analysis_model_type").select_option("D")

        # un-select loud models
        page.locator("#select_all_loud_bayesian").click()

        # explicitly switch to MLE tab before interacting with frequentist controls
        page.locator("#navlink-mle").click()

        # select models
        page.locator("#select_all_frequentist_restricted").click(click_count=2)
        page.locator("#select_all_frequentist_unrestricted").click(click_count=2)
        page.locator("#frequentist_unrestricted-Logistic").check()

        # explicitly switch to toxicr tab before interacting with toxicr controls
        page.locator("#navlink-toxicr").click()
        page.locator("#toxicr_bayesian-Logistic").check()

        # view data tab
        page.get_by_role("link", name="Data").click()
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()

        # save current settings
        page.locator('a:has-text("Settings")').click()
        page.locator("text=Save Analysis").click()

        # execute and wait until complete
        page.locator("text=Run Analysis").click()
        expect(page.locator("#controlPanel")).to_contain_text("Executing, please wait...")

        # view output summary tables
        page.locator('a:has-text("Output")').click()
        expect(page.locator("#frequentist-model-result tbody tr")).to_have_count(2)
        expect(page.locator("#toxicr-bayesian-model-result tbody tr")).to_have_count(2)

        # display frequentist modal
        page.locator("#freq-result-0").click()
        expect(page.locator("#info-table tbody tr")).to_have_count(3)
        page.locator("#close-modal").click()

        # display toxicr bayesian modal
        page.locator("#toxicr-bayesian-result-0").click()
        expect(page.locator("#info-table tbody tr")).to_have_count(3)
        page.locator("#close-modal").click()

        # display toxicr bayesian model average modal
        page.locator("#toxicr-bayesian-result-ma").click()
        expect(page.locator("#ma-result-summary tbody tr")).to_have_count(3)
        page.locator("#close-modal").click()

        page.locator("#selection_model").select_option("0")
        page.locator("#selection_notes").fill("selected!")
        page.locator("#selection_submit").click()
        expect(page.locator(".toast")).to_contain_text("Model selection updated.")

        page.locator('a:has-text("Logic")').click()
        expect(page.locator("#decision-logic tbody tr")).to_have_count(4)
        expect(page.locator("#rule-table tbody tr")).to_have_count(17)

        # Read-only
        page.get_by_role("button", name="Share", exact=True).click()
        with page.expect_popup() as page2_info:
            page.get_by_role("link", name="Open").first.click()
        page2 = page2_info.value

        page2.get_by_role("link", name="Settings").click()
        expect(page2.get_by_role("cell", name="abc")).to_be_visible()

        page2.get_by_role("link", name="Data").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Output").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Logic").click()
        expect(page2.get_by_role("cell", name="Decision Logic")).to_be_visible()

    def test_nested_dichotomous(self):
        # create new analysis and make sure we can execute, view results, and view read-only page
        page = self._create_new_analysis()

        # set main input
        page.locator("#analysis_name").fill("abc")
        page.locator("#analysis_description").fill("def")
        page.locator("#analysis_model_type").select_option("ND")

        # view data tab, add 2 datasets
        page.get_by_role("link", name="Data").click()
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()

        # save current settings
        page.locator('a:has-text("Settings")').click()
        page.get_by_role("button", name="Save Analysis").click()

        # execute and wait until complete
        page.locator("text=Run Analysis").click()
        expect(page.locator("#controlPanel")).to_contain_text("Executing, please wait...")

        # view output summary tables
        page.locator('a:has-text("Output")').click()
        # num rows in results table
        expect(page.locator("#frequentist-model-result tbody tr")).to_have_count(9)

        # check one result
        page.get_by_role("link", name="Nested Logistic (lsc+ilc-)").click()
        expect(page.get_by_role("dialog")).to_contain_text("Nested Logistic (lsc+ilc-)")
        page.locator("#close-modal").click()

        # Read-only
        page.get_by_role("button", name="Share", exact=True).click()
        with page.expect_popup() as page2_info:
            page.get_by_role("link", name="Open").first.click()
        page2 = page2_info.value

        page2.get_by_role("link", name="Settings").click()
        expect(page2.get_by_role("cell", name="abc")).to_be_visible()

        page2.get_by_role("link", name="Data").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Output").click()
        expect(page2.get_by_text("Dataset Name: Dataset #1")).to_be_visible()

        page2.get_by_role("link", name="Logic").click()
        expect(page2.get_by_role("cell", name="Decision Logic")).to_be_visible()

    def test_multi_tumor(self):
        # create new analysis and make sure we can execute, view results, and view read-only page
        page = self._create_new_analysis()

        # set main input
        page.locator("#analysis_name").fill("abc")
        page.locator("#analysis_description").fill("def")
        page.locator("#analysis_model_type").select_option("MT")

        # view data tab, add 3 datasets
        page.get_by_role("link", name="Data").click()
        page.get_by_role("button", name="New").click()

        page.get_by_role("button", name="Load an example dataset").click()

        # 2nd dataset
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()

        # 3rd dataset
        page.get_by_role("button", name="New").click()
        page.get_by_role("button", name="Load an example dataset").click()

        # save current settings
        page.locator('a:has-text("Settings")').click()
        page.locator("text=Save Analysis").click()

        # execute and wait until complete
        page.locator("text=Run Analysis").click()
        expect(page.locator("#controlPanel")).to_contain_text("Executing, please wait...")

        # view output summary tables
        page.locator('a:has-text("Output")').click()

        # check one result (multitumor)
        page.get_by_role("link", name="Multitumor").click()
        expect(page.get_by_role("dialog")).to_contain_text("MS Combo")
        page.locator("#close-modal").click()

        # check one result (individual)
        expect(page.get_by_role("link", name="Multistage 2*")).to_have_count(3)
        page.get_by_role("link", name="Multistage 2*").nth(1).click()
        expect(page.get_by_role("dialog")).to_contain_text("Multistage 2")
        page.locator("#close-modal").click()

        # Read-only
        page.get_by_role("button", name="Share", exact=True).click()
        with page.expect_popup() as page2_info:
            page.get_by_role("link", name="Open").first.click()
        page2 = page2_info.value

        page2.get_by_role("link", name="Settings").click()
        expect(page2.get_by_role("cell", name="abc")).to_be_visible()

        page2.get_by_role("link", name="Data").click()
        expect(page2.get_by_text("Select existing")).to_be_visible()

        page2.get_by_role("link", name="Output").click()
        expect(page2.get_by_text("Model Results")).to_be_visible()

    def test_read_view(self):
        # load existing analyses in our database and confirm we can view everything in read-only mode
        page = self.page
        for pk, model_type in analysis_pks:
            a = Analysis.objects.get(pk=pk)
            self.page.goto(self.url(a.get_absolute_url()))
            self._wait_for_page_ready()

            # check main tab loads
            expect(page.get_by_role("cell", name="Analysis Name:")).to_be_visible(timeout=30_000)

            # check data tab loads
            page.get_by_role("link", name="Data").click()
            expect(page.get_by_text("Dataset Name:")).to_be_visible()

            # check output tab loads
            page.get_by_role("link", name="Output").click()
            if model_type == "multitumor":
                expect(page.get_by_role("heading", name="Model Results")).to_be_visible()
            else:
                expect(page.locator("#frequentist-model-result")).to_be_visible()

            # check logic tab loads (not present with multitumor)
            if model_type != "multitumor":
                page.get_by_role("link", name="Logic").click()
                expect(page.get_by_role("cell", name="Decision Logic")).to_be_visible()

    def test_edit_view(self):
        # load existing analyses in our database and confirm we can view everything in editable mode
        page = self.page
        for pk, model_type in analysis_pks:
            a = Analysis.objects.get(pk=pk)
            self.page.goto(self.url(a.get_edit_url()))
            self._wait_for_page_ready()

            # check main tab loads
            expect(page.locator("#analysis_name")).to_be_visible(timeout=30_000)

            # check data tab loads
            page.get_by_role("link", name="Data").click()
            expect(page.get_by_role("button", name="New")).to_be_visible()

            # check output tab loads
            page.get_by_role("link", name="Output").click()
            if model_type == "multitumor":
                expect(page.get_by_role("heading", name="Model Results")).to_be_visible()
            else:
                expect(page.locator("#frequentist-model-result")).to_be_visible()

            # check logic tab loads (not present with multitumor)
            if model_type != "multitumor":
                page.get_by_role("link", name="Logic").click()
                expect(page.get_by_role("cell", name="Decision Logic")).to_be_visible()

    def test_load_file(self):
        v1_schema = data_path() / "analyses" / "v1.0.json"
        assert v1_schema.exists()

        page = self._create_new_analysis()
        expect(page.locator("#analysis_name")).to_be_visible()

        page.locator("#analysis_name").fill("abc")
        page.get_by_role("button", name="Actions").click()

        page.get_by_text("Load analysis", exact=True).click()
        page.locator("#loadAnalysisFile").set_input_files(v1_schema)

        page.get_by_role("link", name="Output").click()
        page.get_by_text(
            "There are unsaved changes made to the inputs, and the existing outputs may be out of date."
        ).click()
        page.locator("#freq-result-0").click()
        page.get_by_text("Hill Model").click()
        page.locator("#close-modal").click()
