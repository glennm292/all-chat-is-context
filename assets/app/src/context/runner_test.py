import re
from pathlib import Path

from app_schema.testing import assert_api_schema_describes_app

from context.runner import app


def test_the_app_describes_its_api_the_way_its_manifest_says() -> None:
    assert_api_schema_describes_app(app.test_client(), Path(__file__).resolve().parents[2] / "app.toml")


def test_the_page_asks_for_its_script_and_styles_by_version_so_a_change_is_never_served_stale() -> None:
    page = app.test_client().get("/").get_data(as_text=True)
    assert re.search(r'src="/static/app\.js\?v=\d+"', page)
    assert re.search(r'href="/static/style\.css\?v=\d+"', page)
