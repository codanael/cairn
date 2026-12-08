"""End-to-end UI tests of the Jobs page: a real browser, the built UI, the real API and PostgreSQL.

The harness (app, browser, page that may only reach the app) is the one of tests/test_e2e_ui.py. No worker runs
here, so a job started from the page stays waiting.
"""

# ruff: noqa: E402  (runtime imports come after the guard that skips them outside the project image)

import re

import pytest

from conftest import in_project_image

if not in_project_image():
    for _module in ("fastapi", "psycopg", "uvicorn", "playwright"):
        pytest.importorskip(_module)

import psycopg
from playwright.sync_api import Page, expect

import test_e2e_ui

# The fixtures of the end-to-end harness, shared as tests/test_csv_import.py shares the database fixture.
demo_database = test_e2e_ui.demo_database
built_ui = test_e2e_ui.built_ui
base_url = test_e2e_ui.base_url
browser = test_e2e_ui.browser
page = test_e2e_ui.page


def _scalar(url: str, sql: str, *params: object) -> object:
    with psycopg.connect(url) as conn:
        row = conn.execute(sql.encode(), params).fetchone()
        assert row is not None
        return row[0]


def test_e2e_jobs_page_opens_from_the_navigation_and_lists_the_schedules(page: Page) -> None:
    page.goto("/ui/")
    page.get_by_role("navigation", name="Main").get_by_role("link", name="Jobs", exact=True).click()
    expect(page).to_have_url(re.compile(r"/ui/jobs$"))
    expect(page).to_have_title("Jobs · Cairn")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
    schedules = page.get_by_role("table", name="Schedules")
    row = schedules.get_by_role("row").filter(has_text="cleanup_old_jobs")
    expect(row).to_contain_text("Delete finished jobs older than 30 days")
    expect(row).to_contain_text("0 3 * * * (cron, UTC)")
    expect(row).to_contain_text("On")
    expect(page.get_by_role("heading", level=2, name="Recent jobs")).to_be_visible()
    expect(page.get_by_role("alert")).to_have_count(0)


def test_e2e_run_now_adds_a_waiting_job(page: Page, demo_database: str) -> None:
    before = int(str(_scalar(demo_database, "select count(*) from jobs.job where schedule_name = 'cleanup_old_jobs'")))
    page.goto("/ui/jobs")
    page.get_by_role("button", name="Run cleanup_old_jobs now").click()
    expect(page.get_by_role("status").filter(has_text="(cleanup_old_jobs) will start shortly.")).to_be_visible()
    jobs = page.get_by_role("table", name="Recent jobs, newest first")
    first = jobs.get_by_role("row").nth(1)
    expect(first).to_contain_text("cleanup_old_jobs")
    expect(first).to_contain_text("Waiting")
    after = _scalar(demo_database, "select count(*) from jobs.job where schedule_name = 'cleanup_old_jobs'")
    assert after == before + 1


def test_e2e_a_schedule_can_be_turned_off_and_on(page: Page, demo_database: str) -> None:
    page.goto("/ui/jobs")
    row = page.get_by_role("table", name="Schedules").get_by_role("row").filter(has_text="cleanup_old_jobs")
    page.get_by_role("button", name="Turn off cleanup_old_jobs").click()
    expect(page.get_by_role("status").filter(has_text="cleanup_old_jobs is off")).to_be_visible()
    expect(row).to_contain_text("Off")
    assert _scalar(demo_database, "select enabled from jobs.job_schedule where name = 'cleanup_old_jobs'") is False
    page.reload()
    expect(page.get_by_role("button", name="Turn on cleanup_old_jobs")).to_be_visible()
    page.get_by_role("button", name="Turn on cleanup_old_jobs").click()
    expect(page.get_by_role("status").filter(has_text="cleanup_old_jobs is on")).to_be_visible()
    expect(page.get_by_role("button", name="Turn off cleanup_old_jobs")).to_be_visible()
    assert _scalar(demo_database, "select enabled from jobs.job_schedule where name = 'cleanup_old_jobs'") is True


def test_e2e_a_failed_job_shows_its_error_and_the_state_filter_keeps_only_failed_jobs(
    page: Page, demo_database: str
) -> None:
    with psycopg.connect(demo_database) as conn:
        conn.execute(
            b"insert into jobs.job (kind, created_by, state, attempts, finished_at, error)"
            b" values ('noop', 'e2e', 'failed', 3, now(), 'ValueError: the e2e source did not answer')"
        )
        conn.execute(b"insert into jobs.job (kind, created_by) values ('noop', 'e2e')")
    page.goto("/ui/jobs")
    jobs = page.get_by_role("table", name="Recent jobs, newest first")
    expect(jobs).to_contain_text("ValueError: the e2e source did not answer")
    page.get_by_label("State").select_option(label="Failed")
    expect(page).to_have_url(re.compile(r"[?&]state=failed"))
    expect(jobs.get_by_role("row").filter(has_text="Waiting")).to_have_count(0)
    failed = jobs.get_by_role("row").filter(has_text="ValueError: the e2e source did not answer")
    expect(failed).to_contain_text("Failed")
    expect(failed).to_contain_text("3 of 3")
    page.reload()
    expect(page.get_by_label("State")).to_have_value("failed")
    expect(jobs).to_contain_text("ValueError: the e2e source did not answer")


def test_e2e_jobs_page_shows_a_message_when_the_server_fails(page: Page, base_url: str) -> None:
    page.route(re.compile(rf"^{re.escape(base_url)}/jobs/schedules$"), lambda route: route.fulfill(status=500))
    page.goto("/ui/jobs")
    expect(page.get_by_role("alert")).to_contain_text("The schedules could not be loaded")
    expect(page.get_by_role("heading", level=1, name="Jobs")).to_be_visible()
