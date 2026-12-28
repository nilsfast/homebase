"""Tags: yes/no, or one of several values; none on assessments."""

from pathlib import Path

from homebase.core.schema import Schema

from tests.test_settings import running
from tests.test_settings_forms import change, saved, state

SCHEMA = """\
tags:
  zz_crit: {label: Criticality}
  zz_danger: {label: Dangerous}
entities:
  zz_box:
    sections: {}
  zz_check:
    assessment: {of: zz_box}
    sections:
      q: {fields: {answer: string}}
  zz_flat:
    fields:
      name: string
      hot: {type: boolean, label: Hot, display: chips}
"""


def test_tags_with_values_and_none_on_assessments() -> None:
    schema = Schema.from_text(SCHEMA.replace("Criticality}", "C, options: [a, b]}"))
    fields = schema.entities["zz_box"].fields
    assert fields["zz_crit"].options == ["a", "b"] and fields["zz_crit"].is_tag
    assert fields["zz_danger"].type == "boolean" and fields["zz_danger"].is_tag
    assert "zz_crit" not in schema.entities["zz_box"].list_columns
    assert "zz_crit" not in schema.entities["zz_check"].fields
    assert schema.to_dict()["tags"]["zz_crit"]["options"] == ["a", "b"]


def test_record_page_and_settings(tmp_path: Path) -> None:
    with running(tmp_path, SCHEMA) as call:
        api = "/api/inventory"
        box = call(f"{api}/zz_box", {"name": "zz-box"}, "POST")[1]["id"]
        url = f"/inventory/zz_box/{box}"
        page = call(url)[1]
        assert "record-tags" not in page and "Add Criticality" not in page

        # The same for a field of a type without sections.
        flat = call(f"{api}/zz_flat", {"name": "zz-flat", "hot": True}, "POST")[1]
        page = call(f"/inventory/zz_flat/{flat['id']}")[1]
        assert ">Hot</button>" in page and 'data-tags="[&#34;hot&#34;]"' in page
        assert "<dt>Hot</dt>" not in page

        # Stored on an assessment from before: kept, and in nobody's way.
        old = {"subject": box, "assessed_on": "2026-01-01", "zz_crit": True}
        check = call(f"{api}/zz_check", old, "POST")[1]["id"]
        assert call(f"{api}/zz_check/{check}", {"answer": "x"}, "PUT")[0] == 200
        status, page = call(f"/inventory/zz_check/{check}")
        assert status == 200 and "Criticality" not in page
        assert call(f"{api}/zz_check/{check}")[1]["zz_crit"] is True

        # A yes/no tag in use gets values: the old "true" still shows.
        call(f"{api}/zz_box/{box}", {"zz_crit": True}, "PUT")
        values = ["High", "Low"]
        saved(call, change("set", "tags", "zz_crit", "options", value=values))
        assert ">Criticality: Yes</button>" in call(url)[1]
        call(f"{api}/zz_box/{box}", {"zz_crit": "High"}, "PUT")
        assert ">Criticality: High</button>" in call(url)[1]

        settings = call("/settings/tags")[1]
        assert "High\nLow</textarea>" in settings
        assert '"fact-name">Tags</span>' not in call("/settings/type/zz_check")[1]
        saved(call, change("remove", "tags", "zz_crit", "options"))
        assert state(call)["data"]["tags"]["zz_crit"] == {"label": "Criticality"}
        # Assessments have no tags, so their field names do not clash.
        saved(call, change("add", "tags", "answer", value={}))
