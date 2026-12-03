from __future__ import annotations

from pathlib import Path

import pytest
from apscheduler.triggers.interval import IntervalTrigger
from typer.testing import CliRunner

from price_monitor import cli
from price_monitor.config import Settings, get_settings
from price_monitor.models import RunSummary
from price_monitor.scheduler import JOB_ID, build_scheduler, scrape_job
from tests.conftest import T0

runner = CliRunner()


def test_scheduler_registers_interval_job(settings: Settings) -> None:
    settings = settings.model_copy(update={"schedule_interval_minutes": 7})
    scheduler = build_scheduler(settings, "demo")
    job = scheduler.get_job(JOB_ID)
    assert job is not None
    assert isinstance(job.trigger, IntervalTrigger)
    assert job.trigger.interval.total_seconds() == 7 * 60
    assert job.args[1] == "demo"
    assert job.max_instances == 1
    assert job.coalesce is True


def test_scrape_job_runs_a_cycle(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    async def fake_cycle(_settings: Settings, source: str) -> list[RunSummary]:
        calls.append(source)
        return [RunSummary(run_id=1, source="demo", status="success", started_at=T0)]

    monkeypatch.setattr("price_monitor.scheduler.run_cycle", fake_cycle)
    scrape_job(settings, "all")
    assert calls == ["all"]


@pytest.fixture
def cli_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db_path = tmp_path / "cli.db"
    monkeypatch.setenv("DATABASE_PATH", str(db_path))
    monkeypatch.chdir(tmp_path)  # make sure no stray .env is picked up
    get_settings.cache_clear()
    yield db_path
    get_settings.cache_clear()


def test_cli_scrape_uses_selected_source(cli_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, object] = {}

    async def fake_cycle(settings: Settings, source: str) -> list[RunSummary]:
        seen.update(source=source, pages=settings.books_pages)
        return [
            RunSummary(run_id=1, source="books", status="success", started_at=T0, items_scraped=20)
        ]

    monkeypatch.setattr("price_monitor.pipeline.run_cycle", fake_cycle)
    result = runner.invoke(cli.app, ["scrape", "--source", "books", "--pages", "1"])
    assert result.exit_code == 0, result.output
    assert seen == {"source": "books", "pages": 1}
    assert "scraped=20" in result.output


def test_cli_scrape_exit_code_on_failure(cli_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_cycle(settings: Settings, source: str) -> list[RunSummary]:
        return [RunSummary(run_id=1, source="demo", status="failed", started_at=T0, error="x")]

    monkeypatch.setattr("price_monitor.pipeline.run_cycle", fake_cycle)
    assert runner.invoke(cli.app, ["scrape", "-s", "demo"]).exit_code == 1


def test_cli_export_csv_and_stats(cli_env: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "prices.csv"
    result = runner.invoke(cli.app, ["export-csv", "--output", str(out)])
    assert result.exit_code == 0, result.output
    assert out.read_text().startswith("source,external_id,title")
    assert cli_env.exists()
    stats = runner.invoke(cli.app, ["stats"])
    assert "products" in stats.output


def test_cli_export_sheets_disabled(cli_env: Path) -> None:
    result = runner.invoke(cli.app, ["export-sheets"])
    assert result.exit_code == 0
    assert "disabled" in result.output
